"""Shared, transactional ledger for fictional MAX88 VND. No payment integration."""
import os, sqlite3, secrets, itertools, json, time, hashlib
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta

TZ = timezone(timedelta(hours=7))
STARTING = 50_000
MAX_AMOUNT = 1_000_000
ROUND_MS = 30_000
LOCK_MS = 5_000
GAME_BALANCE_LIMIT = 500_000
DEMO_WITHDRAW_DEPOSIT_MIN = 20_000
DEMO_WALLETS = ('DEMO-A', 'DEMO-B', 'DEMO-C')
# Only fixed synthetic choices. No actual banking information is accepted.
DEMO_ACCOUNTS = {key: f"DEMO-ACCT-{index:02d}" for index,key in enumerate(DEMO_WALLETS,1)}
DEMO_BANKS = {key: f"Ngân hàng giả lập {key}" for key in DEMO_WALLETS}
DEMO_OWNERS = {key: f"Chủ ví mẫu {key}" for key in DEMO_WALLETS}


def wallet_parts(wallet):
    if not isinstance(wallet,str):
        return None
    parts=wallet.split("|")
    if len(parts)==1 and parts[0] in DEMO_WALLETS:
        parts=parts*3  # backward compatibility for old saved demo wallets
    if len(parts)!=3 or any(part not in DEMO_WALLETS for part in parts):
        return None
    return tuple(parts)


def wallet_label(wallet):
    parts=wallet_parts(wallet)
    if not parts:
        return "Chưa có ví mô phỏng"
    acct,bank,owner=parts
    return f"{DEMO_BANKS[bank]} · {DEMO_ACCOUNTS[acct]} · {DEMO_OWNERS[owner]}"

GAMES = {
    "taixiu": ("Tài", "Xỉu"),
    "xocdia": ("Chẵn", "Lẻ"),
    "baucua": ("Bầu", "Cua", "Tôm", "Cá", "Gà", "Nai"),
}
DICE = tuple(itertools.product(range(1, 7), repeat=3))
DISCS = tuple(itertools.product(("Đỏ", "Trắng"), repeat=4))
ANIMALS = tuple(itertools.product(GAMES["baucua"], repeat=3))


def now():
    return datetime.now(TZ).strftime("%d/%m/%Y %H:%M:%S")


def fmt(n):
    return f"{n:,}".replace(",", ".")


class Problem(Exception):
    pass


def is_win(game, choice, outcome):
    if game == "taixiu":
        total = sum(outcome)
        return len(set(outcome)) != 1 and (11 <= total <= 17 if choice == "Tài" else 4 <= total <= 10)
    if game == "xocdia":
        return (outcome.count("Đỏ") % 2 == 0) == (choice == "Chẵn")
    return choice in outcome


POOLS = {}
for game, outcomes in (("taixiu", DICE), ("xocdia", DISCS), ("baucua", ANIMALS)):
    for choice in GAMES[game]:
        POOLS[game, choice] = tuple(tuple(o for o in outcomes if is_win(game, choice, o) == win) for win in (False, True))


def simulate(game, choice, stake):
    """Exactly 95% conditional win probability; deliberately non-fair DEMO."""
    win = secrets.randbelow(100) < 95
    outcome = secrets.choice(POOLS[game, choice][int(win)])
    profit = stake * outcome.count(choice) if game == "baucua" else stake * 95 // 100
    return {"outcome": list(outcome), "won": win, "profit": profit if win else -stake,
            "game": game, "choice": choice, "stake": stake, "created": now()}


class Store:
    def __init__(self, path=None):
        self.path = path or os.getenv("DB_PATH", "data/max88.sqlite3")
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        with sqlite3.connect(self.path, timeout=15) as init:
            init.execute("PRAGMA journal_mode=WAL")
        with self.tx() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS users(uid INTEGER PRIMARY KEY, name TEXT NOT NULL, username TEXT NOT NULL, balance INTEGER NOT NULL CHECK(balance >= 0));
            CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, delta INTEGER NOT NULL, kind TEXT NOT NULL, note TEXT NOT NULL, created TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS codes(code TEXT PRIMARY KEY, amount INTEGER NOT NULL, remaining INTEGER NOT NULL, active INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS claims(uid INTEGER NOT NULL, code TEXT NOT NULL, PRIMARY KEY(uid, code));
            CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, kind TEXT NOT NULL, amount INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created TEXT NOT NULL, processed TEXT);
            CREATE TABLE IF NOT EXISTS launches(token_hash TEXT PRIMARY KEY, uid INTEGER NOT NULL, expires INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_launch_user ON launches(uid);
            CREATE TABLE IF NOT EXISTS rounds(uid INTEGER NOT NULL, request_id TEXT NOT NULL, response TEXT NOT NULL, PRIMARY KEY(uid,request_id));
            CREATE INDEX IF NOT EXISTS idx_ledger_user ON ledger(uid,id);
            CREATE INDEX IF NOT EXISTS idx_requests_user ON requests(uid,status);
            CREATE TABLE IF NOT EXISTS timed_bets(uid INTEGER NOT NULL, game TEXT NOT NULL, round_id INTEGER NOT NULL, request_id TEXT NOT NULL, choice TEXT NOT NULL, stake INTEGER NOT NULL, response TEXT, PRIMARY KEY(uid,game,round_id), UNIQUE(uid,request_id));
            CREATE INDEX IF NOT EXISTS idx_timed_due ON timed_bets(round_id) WHERE response IS NULL;
            CREATE TABLE IF NOT EXISTS demo_wallets(uid INTEGER PRIMARY KEY, wallet TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS game_overrides(uid INTEGER PRIMARY KEY, granted_by INTEGER NOT NULL, created TEXT NOT NULL);
            """)
            columns = {row[1] for row in c.execute("PRAGMA table_info(requests)")}
            for column, definition in (("reason", "TEXT NOT NULL DEFAULT ''"), ("destination", "TEXT NOT NULL DEFAULT ''"), ("held", "INTEGER NOT NULL DEFAULT 0")):
                if column not in columns:
                    c.execute(f"ALTER TABLE requests ADD COLUMN {column} {definition}")

    @contextmanager
    def tx(self):
        c = sqlite3.connect(self.path, timeout=15)
        c.row_factory = sqlite3.Row
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    def _post(self, c, uid, delta, kind, note):
        row = c.execute("SELECT balance FROM users WHERE uid=?", (uid,)).fetchone()
        if row is None:
            raise Problem("Không tìm thấy người dùng.")
        balance = row["balance"] + delta
        if balance < 0:
            raise Problem("Không đủ số dư DEMO.")
        c.execute("UPDATE users SET balance=? WHERE uid=?", (balance, uid))
        c.execute("INSERT INTO ledger(uid,delta,kind,note,created) VALUES(?,?,?,?,?)", (uid, delta, kind, note, now()))
        return balance

    def ensure(self, user):
        uid = int(user["id"])
        name = " ".join(str(user.get(k) or "") for k in ("first_name", "last_name")).strip() or "Người chơi"
        username = str(user.get("username") or "")
        with self.tx() as c:
            cur = c.execute("INSERT OR IGNORE INTO users VALUES(?,?,?,0)", (uid, name[:150], username[:100]))
            if cur.rowcount:
                self._post(c, uid, STARTING, "welcome", "Thưởng tân thủ DEMO")
                c.execute("INSERT INTO claims VALUES(?,?)", (uid, "TANTHUMAX88"))
            c.execute("UPDATE users SET name=?,username=? WHERE uid=?", (name[:150], username[:100], uid))
            self._settle_due(c,uid)
            return self._account(c, uid)

    def _account(self, c, uid):
        row = c.execute("SELECT * FROM users WHERE uid=?", (uid,)).fetchone()
        if row is None:
            raise Problem("Tài khoản chưa tồn tại.")
        account = dict(row)
        account["used_codes"] = c.execute("SELECT COUNT(*) FROM claims WHERE uid=?", (uid,)).fetchone()[0]
        return {**account, **self._restrictions(c,uid,account["balance"])}

    def _restrictions(self,c,uid,balance):
        override = c.execute("SELECT 1 FROM game_overrides WHERE uid=?",(uid,)).fetchone() is not None
        total = c.execute("SELECT COALESCE(SUM(delta),0) FROM ledger WHERE uid=? AND kind='deposit'",(uid,)).fetchone()[0]
        return {"game_locked":balance>GAME_BALANCE_LIMIT and not override,
                "game_override":override,"game_lock_limit":GAME_BALANCE_LIMIT,
                "demo_deposit_total":total,"withdraw_deposit_min":DEMO_WITHDRAW_DEPOSIT_MIN,
                "withdraw_eligible":total>=DEMO_WITHDRAW_DEPOSIT_MIN}

    def set_game_override(self,uid,enabled,admin_id):
        with self.tx() as c:
            self._settle_due(c,uid)
            self._account(c,uid)
            if enabled:
                c.execute("INSERT INTO game_overrides VALUES(?,?,?) ON CONFLICT(uid) DO UPDATE SET granted_by=excluded.granted_by,created=excluded.created",(uid,admin_id,now()))
            else:
                c.execute("DELETE FROM game_overrides WHERE uid=?",(uid,))
            return self._account(c,uid)

    @staticmethod
    def check_withdraw_demo(account):
        if not account["withdraw_eligible"]:
            remaining=account["withdraw_deposit_min"]-account["demo_deposit_total"]
            raise Problem(f"Chưa đủ điều kiện thử rút DEMO. Cần thêm {fmt(remaining)} VND nạp mô phỏng được duyệt (tổng tối thiểu {fmt(account['withdraw_deposit_min'])}). Tạo yêu cầu nạp DEMO miễn phí; tuyệt đối không chuyển tiền thật.")

    def account(self, uid):
        with self.tx() as c:
            self._settle_due(c,uid)
            return self._account(c, uid)

    def issue_launch(self, uid):
        """Private-chat keyboard capability, valid 24h and renewed on /start."""
        token = secrets.token_urlsafe(32)
        hashed = hashlib.sha256(token.encode()).hexdigest()
        with self.tx() as c:
            self._account(c, uid)
            c.execute("DELETE FROM launches WHERE expires<? OR uid=?", (int(time.time()), uid))
            c.execute("INSERT INTO launches VALUES(?,?,?)", (hashed, uid, int(time.time())+86400))
        return token

    def account_from_launch(self, token):
        if not isinstance(token, str) or not 40 <= len(token) <= 80:
            raise Problem("Phiên mở app không hợp lệ.")
        hashed = hashlib.sha256(token.encode()).hexdigest()
        with self.tx() as c:
            row = c.execute("SELECT uid FROM launches WHERE token_hash=? AND expires>=?", (hashed, int(time.time()))).fetchone()
            if not row:
                raise Problem("Phiên mở app đã hết hạn.")
            self._settle_due(c,row["uid"])
            return self._account(c, row["uid"])

    def play(self, uid, game, choice, stake, request_id):
        if game not in GAMES or choice not in GAMES[game]:
            raise Problem("Cửa chơi không hợp lệ.")
        if type(stake) != int or not 10_000 <= stake <= MAX_AMOUNT:
            raise Problem("Mức cược DEMO: 10.000–1.000.000 VND.")
        with self.tx() as c:
            old = c.execute("SELECT response FROM rounds WHERE uid=? AND request_id=?", (uid, request_id)).fetchone()
            if old:
                result = json.loads(old[0])
                if (result["game"], result["choice"], result["stake"]) != (game, choice, stake):
                    raise Problem("Mã lượt chơi đã được sử dụng.")
                # Return stored outcome, but keep current balance if other transactions happened.
                result["balance"] = self._account(c, uid)["balance"]
                return result
            account=self._account(c,uid)
            if account["game_locked"]:
                raise Problem("Game DEMO bị khóa vì số dư trên 500.000 VND mô phỏng. Admin có thể mở khóa.")
            if account["balance"] < stake:
                raise Problem("Không đủ số dư DEMO.")
            result = simulate(game, choice, stake)
            result["balance"] = self._post(c, uid, result["profit"], "game", f"{game} / {choice}")
            c.execute("INSERT INTO rounds VALUES(?,?,?)", (uid, request_id, json.dumps(result, ensure_ascii=False)))
            return result

    @staticmethod
    def _ms():
        return time.time_ns() // 1_000_000

    def _settle_due(self, c, uid=None, current_ms=None):
        ms = self._ms() if current_ms is None else current_ms
        args = [ms // ROUND_MS]
        query = "SELECT * FROM timed_bets WHERE response IS NULL AND round_id < ?"
        if uid is not None:
            query += " AND uid=?"
            args.append(uid)
        rows = c.execute(query + " ORDER BY round_id,uid", args).fetchall()
        for row in rows:
            r = simulate(row["game"], row["choice"], row["stake"])
            r["round_id"] = row["round_id"]
            r["created"] = datetime.fromtimestamp((row["round_id"]+1)*ROUND_MS/1000,TZ).strftime("%d/%m/%Y %H:%M:%S")
            payout = row["stake"] + r["profit"]
            if payout:
                self._post(c,row["uid"],payout,"game_payout",f"DEMO {row['game']} / phiên {row['round_id']}")
            r["balance"] = self._account(c,row["uid"])["balance"]
            response = json.dumps(r,ensure_ascii=False)
            c.execute("UPDATE timed_bets SET response=? WHERE uid=? AND request_id=?", (response,row["uid"],row["request_id"]))
            c.execute("INSERT INTO rounds VALUES(?,?,?)", (row["uid"],row["request_id"],response))

    def settle_due(self, uid=None, current_ms=None):
        with self.tx() as c:
            self._settle_due(c,uid,current_ms)

    def place_round_bet(self, uid, game, choice, stake, request_id, round_id, current_ms=None):
        if game not in GAMES or choice not in GAMES[game]:
            raise Problem("Cửa chơi không hợp lệ.")
        if type(stake) != int or not 10_000 <= stake <= MAX_AMOUNT:
            raise Problem("Mức cược DEMO: 10.000–1.000.000 VND.")
        with self.tx() as c:
            ms = self._ms() if current_ms is None else current_ms
            self._settle_due(c,uid,ms)
            old = c.execute("SELECT * FROM timed_bets WHERE uid=? AND request_id=?", (uid,request_id)).fetchone()
            if old:
                if (old["game"],old["choice"],old["stake"],old["round_id"]) != (game,choice,stake,round_id):
                    raise Problem("Mã lượt chơi đã được sử dụng.")
                return {"round_id":round_id,"choice":choice,"stake":stake,"request_id":request_id,"balance":self._account(c,uid)["balance"],"settled":bool(old["response"])}
            if c.execute("SELECT 1 FROM rounds WHERE uid=? AND request_id=?", (uid,request_id)).fetchone():
                raise Problem("Mã lượt chơi đã được sử dụng.")
            if round_id != ms // ROUND_MS or ms >= (round_id+1)*ROUND_MS-LOCK_MS:
                raise Problem("Phiên DEMO đã khóa. Hãy chờ phiên kế tiếp.")
            if c.execute("SELECT 1 FROM timed_bets WHERE uid=? AND game=? AND round_id=?", (uid,game,round_id)).fetchone():
                raise Problem("Bạn đã chọn cửa trong phiên này.")
            if self._account(c,uid)["game_locked"]:
                raise Problem("Game DEMO bị khóa vì số dư trên 500.000 VND mô phỏng. Admin có thể mở khóa.")
            balance = self._post(c,uid,-stake,"game_stake",f"DEMO {game} / phiên {round_id}")
            c.execute("INSERT INTO timed_bets(uid,game,round_id,request_id,choice,stake) VALUES(?,?,?,?,?,?)",(uid,game,round_id,request_id,choice,stake))
            return {"round_id":round_id,"choice":choice,"stake":stake,"request_id":request_id,"balance":balance,"settled":False}

    def round_state(self, uid, game, current_ms=None):
        if game not in GAMES:
            raise Problem("Trò chơi không hợp lệ.")
        with self.tx() as c:
            ms = self._ms() if current_ms is None else current_ms
            rid = ms // ROUND_MS
            self._settle_due(c,uid,ms)
            bet = c.execute("SELECT round_id,choice,stake,request_id FROM timed_bets WHERE uid=? AND game=? AND round_id=?", (uid,game,rid)).fetchone()
            old = c.execute("SELECT response FROM timed_bets WHERE uid=? AND game=? AND round_id=?", (uid,game,rid-1)).fetchone()
            if old and old["response"]:
                last = json.loads(old["response"])
            else:
                # A no-bet result is illustrative and stable across refreshes.
                pool = {"taixiu":DICE,"xocdia":DISCS,"baucua":ANIMALS}[game]
                n = int.from_bytes(hashlib.sha256(f"demo-visible:{uid}:{game}:{rid-1}".encode()).digest(),"big")
                last = {"round_id":rid-1,"outcome":list(pool[n%len(pool)]),"won":None,"profit":0,"stake":0,"game":game,"choice":None}
            account=self._account(c,uid)
            return {"game":game,"round_id":rid,"server_ms":ms,"ends_ms":(rid+1)*ROUND_MS,
                    "locks_ms":(rid+1)*ROUND_MS-LOCK_MS,
                    "current_bet":dict(bet) if bet else None,"last_result":last,
                    "balance":account["balance"], **self._restrictions(c,uid,account["balance"])}

    def history(self, uid, limit=10):
        with self.tx() as c:
            self._settle_due(c,uid)
            rows = c.execute("SELECT response FROM rounds WHERE uid=? ORDER BY rowid DESC LIMIT ?", (uid, limit))
            return [json.loads(r[0]) for r in rows]

    def adjust(self, uid, delta, note):
        if not delta or abs(delta) > 100_000_000:
            raise Problem("Số điểm không hợp lệ.")
        with self.tx() as c:
            return self._post(c, uid, delta, "admin_credit" if delta > 0 else "admin_debit", note[:300])

    def get_wallet(self,uid):
        with self.tx() as c:
            row=c.execute("SELECT wallet FROM demo_wallets WHERE uid=?",(uid,)).fetchone()
            return row["wallet"] if row else None

    def set_wallet(self,uid,wallet):
        if wallet_parts(wallet) is None:
            raise Problem("Chỉ được chọn thông tin ví DEMO có sẵn.")
        with self.tx() as c:
            self._account(c,uid)
            c.execute("INSERT INTO demo_wallets VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET wallet=excluded.wallet",(uid,wallet))

    @staticmethod
    def validate_amount(kind,amount):
        if kind not in ("deposit","withdraw") or type(amount)!=int:
            raise Problem("Số điểm DEMO không hợp lệ.")
        minimum=10_000 if kind=="deposit" else 100_000
        maximum=1_000_000 if kind=="deposit" else 100_000_000
        if not minimum <= amount <= maximum:
            raise Problem(f"Số điểm DEMO {fmt(minimum)}–{fmt(maximum)} VND.")

    def create_draft(self,uid,kind,amount, destination=""):
        self.validate_amount(kind,amount)
        with self.tx() as c:
            self._settle_due(c,uid)
            a=self._account(c,uid)
            if kind=="withdraw":
                # Draft previews are allowed before eligibility; no points are held.
                # The eligibility check remains atomic in confirm_request.
                if wallet_parts(destination) is None:
                    raise Problem("Chọn ví DEMO trước.")
                if a["balance"]<amount:
                    raise Problem(f"Số dư không đủ. Số dư hiện tại: {fmt(a['balance'])} VND mô phỏng.")
            if c.execute("SELECT 1 FROM requests WHERE uid=? AND kind=? AND status='pending'",(uid,kind)).fetchone():
                raise Problem("Bạn đã có yêu cầu DEMO đang chờ.")
            c.execute("UPDATE requests SET status='cancelled',processed=? WHERE uid=? AND kind=? AND status='draft'",(now(),uid,kind))
            return c.execute("INSERT INTO requests(uid,kind,amount,status,created,destination) VALUES(?,?,?,'draft',?,?)",(uid,kind,amount,now(),destination)).lastrowid

    def create_deposit_draft(self,uid,amount):
        return self.create_draft(uid,"deposit",amount)

    def confirm_request(self,uid,rid,kind):
        with self.tx() as c:
            row=c.execute("SELECT * FROM requests WHERE id=? AND uid=? AND kind=? AND status='draft'",(rid,uid,kind)).fetchone()
            if not row:
                raise Problem("Phiếu DEMO không còn hợp lệ hoặc đã xác nhận.")
            if c.execute("SELECT 1 FROM requests WHERE uid=? AND kind=? AND status='pending'",(uid,kind)).fetchone():
                raise Problem("Bạn đã có yêu cầu DEMO chờ duyệt.")
            self._settle_due(c,uid)
            if kind=="withdraw":
                self.check_withdraw_demo(self._account(c,uid))
                self._post(c,uid,-row["amount"],"withdraw_hold",f"Giữ điểm DEMO #{rid}")
            c.execute("UPDATE requests SET status='pending',held=? WHERE id=?",(int(kind=="withdraw"),rid))
            return dict(row)

    def confirm_deposit(self,uid,rid):
        return self.confirm_request(uid,rid,"deposit")

    def cancel_request(self,uid,rid,kind):
        with self.tx() as c:
            result=c.execute("UPDATE requests SET status='cancelled',processed=? WHERE id=? AND uid=? AND kind=? AND status='draft'",(now(),rid,uid,kind))
            if not result.rowcount:
                raise Problem("Phiếu DEMO không còn hợp lệ hoặc đã xác nhận.")

    def cancel_deposit(self,uid,rid):
        self.cancel_request(uid,rid,"deposit")

    def make_request(self,uid,kind,amount):
        # Internal convenience; all customer flows show a draft before confirmation.
        destination=self.get_wallet(uid) if kind=="withdraw" else ""
        rid=self.create_draft(uid,kind,amount,destination)
        self.confirm_request(uid,rid,kind)
        return rid

    def pending(self):
        with self.tx() as c:
            return [dict(r) for r in c.execute("SELECT * FROM requests WHERE status='pending' ORDER BY id")]

    def review(self,rid,approve,reason=""):
        if not approve and (not isinstance(reason,str) or not 1 <= len(reason.strip()) <= 300):
            raise Problem("Nhập lý do từ chối (1–300 ký tự).")
        reason=reason.strip() if not approve else ""
        with self.tx() as c:
            req=c.execute("SELECT * FROM requests WHERE id=? AND status='pending'",(rid,)).fetchone()
            if not req:
                raise Problem("Yêu cầu không tồn tại hoặc đã xử lý.")
            self._settle_due(c,req["uid"])
            if approve:
                if req["kind"]=="deposit":
                    self._post(c,req["uid"],req["amount"],"deposit",f"Yêu cầu DEMO #{rid}")
                elif not req["held"]:
                    self._post(c,req["uid"],-req["amount"],"withdraw",f"Yêu cầu DEMO #{rid}")
            elif req["kind"]=="withdraw" and req["held"]:
                self._post(c,req["uid"],req["amount"],"withdraw_refund",f"Hoàn điểm DEMO #{rid}")
            c.execute("UPDATE requests SET status=?,processed=?,reason=?,held=0 WHERE id=?",("approved" if approve else "rejected",now(),reason,rid))
            return {**dict(req),"reason":reason,"status":"approved" if approve else "rejected"}

    def add_code(self, code, amount, uses):
        if not (code.isascii() and code.replace("_", "").isalnum() and 2 <= len(code) <= 32 and code != "TANTHUMAX88" and 0 < amount <= 10_000_000 and 0 < uses <= 100_000):
            raise Problem("Mã, số điểm hoặc lượt không hợp lệ.")
        with self.tx() as c:
            if c.execute("SELECT 1 FROM codes WHERE code=?", (code,)).fetchone():
                raise Problem("Mã đã tồn tại; hãy dùng tên khác.")
            c.execute("INSERT INTO codes(code,amount,remaining) VALUES(?,?,?)", (code, amount, uses))

    def del_code(self, code):
        with self.tx() as c:
            c.execute("UPDATE codes SET active=0 WHERE code=?", (code,))

    def list_codes(self):
        with self.tx() as c:
            return [dict(r) for r in c.execute("SELECT * FROM codes ORDER BY code")]

    def redeem(self, uid, code):
        with self.tx() as c:
            row = c.execute("SELECT * FROM codes WHERE code=? AND active=1 AND remaining>0", (code,)).fetchone()
            if not row:
                raise Problem("Mã không tồn tại hoặc đã hết lượt.")
            if c.execute("SELECT 1 FROM claims WHERE uid=? AND code=?", (uid, code)).fetchone():
                raise Problem("Bạn đã dùng mã này.")
            c.execute("INSERT INTO claims VALUES(?,?)", (uid, code))
            c.execute("UPDATE codes SET remaining=remaining-1 WHERE code=?", (code,))
            return self._post(c, uid, row["amount"], "giftcode", code)

    def users_detailed(self):
        with self.tx() as c:
            self._settle_due(c)
            accounts = [dict(r) for r in c.execute("SELECT * FROM users ORDER BY uid")]
            for a in accounts:
                a.update(self._restrictions(c,a["uid"],a["balance"]))
                a["credits"] = [dict(r) for r in c.execute("SELECT delta,kind,note,created FROM ledger WHERE uid=? AND kind IN ('deposit','admin_credit') ORDER BY id DESC", (a["uid"],))]
                a["requests"] = [dict(r) for r in c.execute("SELECT kind,amount,status,created,processed,reason,destination FROM requests WHERE uid=? AND (kind='withdraw' OR status!='approved') ORDER BY id DESC", (a["uid"],))]
            return accounts
