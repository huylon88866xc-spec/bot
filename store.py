"""Shared, transactional ledger for fictional MAX88 VND. No payment integration."""
import os, sqlite3, secrets, itertools, json, time, hashlib
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta

TZ = timezone(timedelta(hours=7))
STARTING = 50_000
MAX_AMOUNT = 1_000_000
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
            """)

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
            return self._account(c, uid)

    def _account(self, c, uid):
        row = c.execute("SELECT * FROM users WHERE uid=?", (uid,)).fetchone()
        if row is None:
            raise Problem("Tài khoản chưa tồn tại.")
        account = dict(row)
        account["used_codes"] = c.execute("SELECT COUNT(*) FROM claims WHERE uid=?", (uid,)).fetchone()[0]
        return account

    def account(self, uid):
        with self.tx() as c:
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
            if self._account(c, uid)["balance"] < stake:
                raise Problem("Không đủ số dư DEMO.")
            result = simulate(game, choice, stake)
            result["balance"] = self._post(c, uid, result["profit"], "game", f"{game} / {choice}")
            c.execute("INSERT INTO rounds VALUES(?,?,?)", (uid, request_id, json.dumps(result, ensure_ascii=False)))
            return result

    def history(self, uid, limit=10):
        with self.tx() as c:
            rows = c.execute("SELECT response FROM rounds WHERE uid=? ORDER BY rowid DESC LIMIT ?", (uid, limit))
            return [json.loads(r[0]) for r in rows]

    def adjust(self, uid, delta, note):
        if not delta or abs(delta) > 100_000_000:
            raise Problem("Số điểm không hợp lệ.")
        with self.tx() as c:
            return self._post(c, uid, delta, "admin_credit" if delta > 0 else "admin_debit", note[:300])

    def make_request(self, uid, kind, amount):
        if kind not in ("deposit", "withdraw") or not 20_000 <= amount <= MAX_AMOUNT:
            raise Problem("Chọn số điểm DEMO từ 20.000 đến 1.000.000.")
        with self.tx() as c:
            a = self._account(c, uid)
            if kind == "withdraw" and a["balance"] < amount:
                raise Problem("Không đủ số dư DEMO.")
            if c.execute("SELECT 1 FROM requests WHERE uid=? AND kind=? AND status='pending'", (uid, kind)).fetchone():
                raise Problem("Bạn đã có yêu cầu DEMO đang chờ.")
            return c.execute("INSERT INTO requests(uid,kind,amount,created) VALUES(?,?,?,?)", (uid, kind, amount, now())).lastrowid

    def pending(self):
        with self.tx() as c:
            return [dict(r) for r in c.execute("SELECT * FROM requests WHERE status='pending' ORDER BY id")]

    def review(self, rid, approve):
        with self.tx() as c:
            req = c.execute("SELECT * FROM requests WHERE id=? AND status='pending'", (rid,)).fetchone()
            if not req:
                raise Problem("Yêu cầu không tồn tại hoặc đã xử lý.")
            if approve:
                delta = req["amount"] * (1 if req["kind"] == "deposit" else -1)
                self._post(c, req["uid"], delta, req["kind"], f"Yêu cầu DEMO #{rid}")
            c.execute("UPDATE requests SET status=?,processed=? WHERE id=?", ("approved" if approve else "rejected", now(), rid))
            return dict(req)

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
            accounts = [dict(r) for r in c.execute("SELECT * FROM users ORDER BY uid")]
            for a in accounts:
                a["credits"] = [dict(r) for r in c.execute("SELECT delta,kind,note,created FROM ledger WHERE uid=? AND kind IN ('deposit','admin_credit') ORDER BY id DESC", (a["uid"],))]
                a["requests"] = [dict(r) for r in c.execute("SELECT amount,status,created,processed FROM requests WHERE uid=? AND kind='deposit' AND status!='approved' ORDER BY id DESC", (a["uid"],))]
            return accounts
