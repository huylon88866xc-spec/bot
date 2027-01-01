"""MAX88 Telegram interface. All data represents nonredeemable simulated VND."""
import asyncio
import logging
import json
from pathlib import Path
import os
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode
import httpx
from store import Problem, fmt

LOG = logging.getLogger("max88.bot")
NOTICE = "DEMO • VND mô phỏng • Không nạp/rút tiền thật, không quy đổi."
SUPPORT = "@hotromax88"
WELCOME = "🌸 MAX88 — VÀNG TẾ 🧧"

class TelegramError(Exception):
    pass

def chunks(lines, limit=3500):
    text = ""
    for line in lines:
        # Safe for Telegram's UTF-16 character accounting and very long inputs.
        while len(line.encode("utf-16-le")) // 2 > limit:
            head, line = line[:limit//2], line[limit//2:]
            if text:
                yield text
                text = ""
            yield head
        if len((text + "\n" + line).encode("utf-16-le")) // 2 > limit:
            yield text
            text = ""
        text += ("\n" if text else "") + line
    if text:
        yield text

class TelegramBot:
    def __init__(self, db, token):
        self.db = db
        self.token = token
        self.admin = int(os.getenv("ADMIN_ID", "0") or 0)
        self.url = os.getenv("MINI_APP_URL", "").strip()
        if not self.url:
            domain = os.getenv("RAILWAY_PUBLIC_DOMAIN", "").strip()
            if domain:
                self.url = "https://" + domain
        parsed = urlparse(self.url)
        if parsed.scheme != "https" or not parsed.netloc:
            self.url = ""
        self.state = {}

    async def api(self, method, payload=None, timeout=40):
        try:
            response = await self.client.post(f"https://api.telegram.org/bot{self.token}/{method}", json=payload or {}, timeout=timeout)
            data = response.json()
            if not data.get("ok"):
                raise TelegramError(f"Telegram {method}: {data.get('error_code', response.status_code)}")
            return data["result"]
        except (httpx.HTTPError, ValueError):
            # Do not expose a token-bearing request URL via exception tracebacks.
            raise TelegramError(f"Không thể gọi Telegram {method}") from None

    async def send(self, chat, text, keyboard=None):
        payload = {"chat_id": chat, "text": text}
        if keyboard:
            payload["reply_markup"] = keyboard
        return await self.api("sendMessage", payload)

    def keyboard(self, uid):
        play = {"text": "🎲 Chơi Game"}
        if self.url:
            parsed = urlparse(self.url)
            query = dict(parse_qsl(parsed.query))
            query["launch"] = self.db.issue_launch(uid)
            play["web_app"] = {"url": urlunparse(parsed._replace(query=urlencode(query), fragment=""))}
        rows = [[play], ["📥 Nạp DEMO", "📤 Rút DEMO"], ["👤 Tài khoản", "📜 Lịch sử"], ["🎁 Nhập code", "💬 Hỗ trợ"], ["🏠 Menu"]]
        if uid == self.admin:
            rows += [["👥 /users", "📥 Duyệt nạp DEMO"], ["📤 Duyệt rút DEMO", "➕ Cộng điểm"], ["➖ Trừ điểm", "📢 Thông báo"], ["👑 Bảng ADMIN"]]
        return {"keyboard": [[x if isinstance(x, dict) else {"text": x} for x in row] for row in rows],
                "resize_keyboard": True, "is_persistent": True}

    async def welcome(self, uid):
        a = self.db.account(uid)
        caption = f"{WELCOME}\nChào mừng bạn đến MAX88!\n💎 Số dư: {fmt(a['balance'])} VND\n\n{NOTICE}\n🎮 Xác suất thắng DEMO: 95% mỗi lượt.\n🎁 Tân thủ: 50.000 VND mô phỏng (một lần)."
        keyboard = self.keyboard(uid)
        banner = Path(__file__).resolve().parent / "static" / "max88_banner.png"
        if banner.is_file():
            try:
                with banner.open("rb") as f:
                    r = await self.client.post(
                        f"https://api.telegram.org/bot{self.token}/sendPhoto",
                        data={"chat_id":str(uid),"caption":caption,"reply_markup":json.dumps(keyboard, ensure_ascii=False)},
                        files={"photo":("max88_banner.png",f,"image/png")},timeout=45)
                if r.is_success and r.json().get("ok"):
                    return
            except (httpx.HTTPError, ValueError):
                pass  # Text fallback, no credential-bearing error messages.
        await self.send(uid, caption, keyboard)

    async def users(self, uid):
        accounts = self.db.users_detailed()
        lines = [f"👥 DANH SÁCH NGƯỜI DÙNG — Tổng: {len(accounts)}", NOTICE]
        for i, a in enumerate(accounts, 1):
            lines += ["━━━━━━━━━━━━━━━━━━", f"{i}. {a['name']}", f"👤 @{a['username']}" if a["username"] else "👤 Chưa có username", f"🆔 ID: {a['uid']}", f"💎 Số dư: {fmt(a['balance'])} VND", "📥 LỊCH SỬ NẠP / CỘNG DEMO:"]
            for row in a["credits"]:
                lines.append(f"✅ +{fmt(row['delta'])} VND | {row['created']} | {row['note']}")
            for row in a["requests"]:
                status = {"pending": "Chờ duyệt", "rejected": "Từ chối"}.get(row["status"], row["status"])
                lines.append(f"• {fmt(row['amount'])} VND | {row['created']} | {status}" + (f" | Xử lý: {row['processed']}" if row["processed"] else ""))
            if not a["credits"] and not a["requests"]:
                lines.append("Chưa có giao dịch nạp DEMO.")
            lines.append(f"📊 Tổng đã cộng: {fmt(sum(r['delta'] for r in a['credits']))} VND · {len(a['credits'])} lần")
        for part in chunks(lines):
            await self.send(uid, part)

    async def review_list(self, uid, kind):
        rows = [r for r in self.db.pending() if r["kind"] == kind]
        if not rows:
            await self.send(uid, "Không có yêu cầu DEMO đang chờ.")
            return
        for r in rows[:30]:
            await self.send(uid, f"Yêu cầu DEMO #{r['id']}\nID: {r['uid']}\n{fmt(r['amount'])} VND\n{r['created']}\n{NOTICE}",
                            {"inline_keyboard": [[{"text":"✅ Duyệt DEMO","callback_data":f"approve:{r['id']}"},{"text":"❌ Từ chối","callback_data":f"reject:{r['id']}"}]]})
        if len(rows) > 30:
            await self.send(uid, "Đang hiện 30 yêu cầu đầu. Bấm lại sau khi xử lý.")

    async def admin_help(self, uid):
        await self.send(uid, "👑 BẢNG ADMIN MAX88\n/users — tài khoản, lịch sử nạp/cộng DEMO\n/addpoints ID DIEM\n/trutien ID DIEM | LÝ DO\n/addcode CODE DIEM LUOT\n/delcode CODE\n/listcode\n/congnap ID DIEM (cộng DEMO)\n/thongbao NỘI DUNG\n/duyet ID_YEU_CAU\n/tuchoi ID_YEU_CAU\n" + NOTICE, self.keyboard(uid))

    async def review(self, uid, rid, approved):
        r = self.db.review(rid, approved)
        status = "đã duyệt" if approved else "đã từ chối"
        await self.send(uid, f"✅ Yêu cầu DEMO #{rid} {status}.")
        try:
            await self.send(r["uid"], f"Yêu cầu DEMO #{rid}: {status}.\nSố dư: {fmt(self.db.account(r['uid'])['balance'])} VND\n{NOTICE}")
        except TelegramError:
            pass

    async def handle(self, update):
        cb = update.get("callback_query")
        if cb:
            uid = cb["from"]["id"]
            data = cb.get("data", "")
            await self.api("answerCallbackQuery", {"callback_query_id": cb["id"]})
            if uid == self.admin and data.startswith(("approve:", "reject:")):
                try:
                    await self.review(uid, int(data.split(":")[1]), data.startswith("approve:"))
                except (ValueError, Problem) as e:
                    await self.send(uid, str(e) if isinstance(e, Problem) else "Mã yêu cầu không hợp lệ.")
            return
        msg = update.get("message")
        if not msg or msg.get("chat", {}).get("type") != "private" or not msg.get("from") or not msg.get("text"):
            return
        user = msg["from"]
        uid = user["id"]
        text = msg["text"].strip()
        command, _, args = text.partition(" ")
        command = command.split("@", 1)[0]
        a = self.db.ensure(user)
        admin = uid == self.admin and self.admin != 0
        try:
            if command in ("/start", "/menu") or text == "🏠 Menu":
                self.state.pop(uid, None)
                await self.welcome(uid)
            elif text == "🎲 Chơi Game":
                if self.url:
                    await self.send(uid, "Mở MAX88 DEMO để chơi.", {"inline_keyboard": [[{"text": "🎮 Chơi Game", "web_app": {"url": self.url}}]]})
                else:
                    await self.send(uid, "Mini App chưa có URL HTTPS. Admin cần cài MINI_APP_URL.")
            elif command == "/account" or text == "👤 Tài khoản":
                await self.send(uid, f"👤 TÀI KHOẢN\nID: {uid}\n💎 Số dư: {fmt(a['balance'])} VND\n🎁 Code đã dùng: {a['used_codes']}\n\n{NOTICE}")
            elif text == "💬 Hỗ trợ" or command == "/help":
                await self.send(uid, f"💬 Hỗ trợ MAX88: {SUPPORT}\n{NOTICE}", {"inline_keyboard": [[{"text": "Liên hệ hỗ trợ", "url": "https://t.me/hotromax88"}]]})
            elif text == "📜 Lịch sử":
                rounds = self.db.history(uid)
                lines = ["📜 LỊCH SỬ CHƠI DEMO", NOTICE]
                lines += [f"{r['created']} | {r['choice']} | {'+' if r['won'] else ''}{fmt(r['profit'])} VND" for r in rounds]
                if not rounds:
                    lines.append("Chưa có lượt chơi.")
                await self.send(uid, "\n".join(lines))
            elif text == "🎁 Nhập code":
                self.state[uid] = "code"
                await self.send(uid, "Nhập mã giftcode DEMO:")
            elif command == "/usecode" or (not text.startswith("/") and self.state.get(uid) == "code"):
                self.state.pop(uid, None)
                bal = self.db.redeem(uid, (args if command == "/usecode" else text).strip().upper())
                await self.send(uid, f"🎁 Nhập mã thành công! Số dư DEMO: {fmt(bal)} VND.")
            elif text in ("📥 Nạp DEMO", "📤 Rút DEMO"):
                self.state[uid] = "deposit" if text.startswith("📥") else "withdraw"
                await self.send(uid, "Nhập số VND mô phỏng (20.000–1.000.000). Nạp/rút DEMO chỉ cộng/trừ điểm sau khi Admin duyệt; KHÔNG chuyển tiền, KHÔNG nhập thông tin ngân hàng.")
            elif admin and (command == "/users" or text == "👥 /users"):
                await self.users(uid)
            elif admin and text in ("📥 Duyệt nạp DEMO", "📤 Duyệt rút DEMO"):
                await self.review_list(uid, "deposit" if text.startswith("📥") else "withdraw")
            elif admin and (command == "/admin" or text == "👑 Bảng ADMIN"):
                await self.admin_help(uid)
            elif admin and text in ("➕ Cộng điểm", "➖ Trừ điểm", "📢 Thông báo"):
                self.state[uid] = {"➕ Cộng điểm":"add", "➖ Trừ điểm":"sub", "📢 Thông báo":"broadcast"}[text]
                await self.send(uid, "Nhập ID DIEM | Lý do (lý do tùy chọn)." if text != "📢 Thông báo" else "Nhập nội dung thông báo DEMO.")
            elif admin and (command in ("/addpoints", "/congnap", "/trutien") or (not text.startswith("/") and self.state.get(uid) in ("add", "sub"))):
                mode = self.state.pop(uid, None)
                raw = args if text.startswith("/") else text
                left, _, note = raw.partition("|")
                target, amount = map(int, left.split())
                if amount <= 0:
                    raise Problem("Số điểm phải dương.")
                delta = -amount if command == "/trutien" or (not text.startswith("/") and mode == "sub") else amount
                bal = self.db.adjust(target, delta, note.strip() or "Admin điều chỉnh DEMO")
                await self.send(uid, f"✅ Đã điều chỉnh DEMO ID {target}. Số dư: {fmt(bal)} VND.")
                try:
                    await self.send(target, f"Admin đã {'cộng' if delta > 0 else 'trừ'} {fmt(abs(delta))} VND mô phỏng.\n{NOTICE}")
                except TelegramError:
                    pass
            elif admin and (command == "/thongbao" or (not text.startswith("/") and self.state.get(uid) == "broadcast")):
                self.state.pop(uid, None)
                announcement = args if command == "/thongbao" else text
                if not announcement:
                    raise Problem("Nhập nội dung thông báo.")
                sent = 0
                for target in self.db.users_detailed():
                    try:
                        await self.send(target["uid"], ("📢 MAX88 DEMO\n" + announcement)[:3500])
                        sent += 1
                    except TelegramError:
                        pass
                    await asyncio.sleep(.08)
                await self.send(uid, f"Đã gửi đến {sent} tài khoản.")
            elif admin and command == "/addcode":
                code, amount, uses = args.split()
                self.db.add_code(code.upper(), int(amount), int(uses))
                await self.send(uid, "✅ Đã tạo mã DEMO.")
            elif admin and command == "/delcode":
                self.db.del_code(args.strip().upper())
                await self.send(uid, "Đã vô hiệu hóa mã.")
            elif admin and command == "/listcode":
                lines = ["🎁 DANH SÁCH CODE DEMO"] + [f"{r['code']} | {fmt(r['amount'])} VND | {r['remaining']} lượt | {'Bật' if r['active'] else 'Tắt'}" for r in self.db.list_codes()]
                for part in chunks(lines):
                    await self.send(uid, part)
            elif admin and command in ("/duyet", "/tuchoi"):
                await self.review(uid, int(args), command == "/duyet")
            elif not text.startswith("/") and self.state.get(uid) in ("deposit", "withdraw"):
                kind = self.state.pop(uid)
                amount = int(text.replace(".", "").replace(",", ""))
                rid = self.db.make_request(uid, kind, amount)
                await self.send(uid, f"Yêu cầu DEMO #{rid} đang chờ duyệt.\n{NOTICE}")
                if self.admin:
                    try:
                        await self.send(self.admin, f"📥 Yêu cầu {'nạp' if kind == 'deposit' else 'rút'} DEMO #{rid}\nID: {uid}\n{fmt(amount)} VND mô phỏng", {"inline_keyboard": [[{"text":"✅ Duyệt DEMO","callback_data":f"approve:{rid}"},{"text":"❌ Từ chối","callback_data":f"reject:{rid}"}]]})
                    except TelegramError:
                        pass
            else:
                await self.send(uid, "Chọn một chức năng trong menu MAX88 DEMO.", self.keyboard(uid))
        except (ValueError, Problem) as e:
            await self.send(uid, f"⚠️ {str(e) if isinstance(e, Problem) else 'Dữ liệu chưa đúng; vui lòng nhập lại.'}")

    async def run(self):
        async with httpx.AsyncClient() as client:
            self.client = client
            offset = None
            setup = False
            while True:
                try:
                    if not setup:
                        await self.api("deleteWebhook", {"drop_pending_updates": False})
                        if self.url:
                            await self.api("setChatMenuButton", {"menu_button": {"type":"web_app", "text":"Chơi Game", "web_app":{"url":self.url}}})
                        else:
                            await self.api("setChatMenuButton", {"menu_button":{"type":"default"}})
                        setup = True
                        LOG.info("Telegram polling hoạt động.")
                    params = {"timeout":25, "allowed_updates":["message","callback_query"]}
                    if offset is not None:
                        params["offset"] = offset
                    updates = await self.api("getUpdates", params)
                    for update in updates:
                        offset = update["update_id"] + 1
                        try:
                            await self.handle(update)
                        except Exception as e:
                            LOG.warning("Không xử lý được update (%s).", type(e).__name__)
                except TelegramError as e:
                    LOG.warning("%s; thử lại sau 5 giây.", e)
                    await asyncio.sleep(5)
