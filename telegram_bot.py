"""MAX88 Telegram interface. All data represents nonredeemable simulated VND."""
import asyncio
import logging
import json
import io
from PIL import Image, ImageDraw, ImageFont
from reportlab.graphics.barcode.qr import QrCodeWidget
from pathlib import Path
import os
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode
import httpx
from store import Problem, fmt, DEMO_WALLETS, GAME_BALANCE_LIMIT, DEMO_WITHDRAW_DEPOSIT_MIN, DEMO_ACCOUNTS, DEMO_BANKS, DEMO_OWNERS, wallet_label, wallet_parts

LOG = logging.getLogger("max88.bot")
NOTICE = "DEMO • VND mô phỏng • Không nạp/rút tiền thật, không quy đổi."
SUPPORT = "@hotromax88"
WELCOME = "🌸 MAX88 — VÀNG TẾ 🧧"
GAME_RULE = f"🔒 Game DEMO khóa khi số dư trên {fmt(GAME_BALANCE_LIMIT)} VND mô phỏng, trừ khi Admin cấp quyền."
WITHDRAW_RULE = f"💡 Thử rút điểm DEMO cần tổng nạp mô phỏng được duyệt {fmt(DEMO_WITHDRAW_DEPOSIT_MIN)} VND trở lên. Yêu cầu điểm DEMO miễn phí, không chuyển tiền thật."
UNLOCK_BUTTON = "🔓 Mở khóa game DEMO"
RESET_LOCK_BUTTON = "🔒 Bỏ quyền mở khóa"

DEPOSIT_BUTTON = "💰 Nạp tiền DEMO"
WITHDRAW_BUTTON = "💸 Rút tiền DEMO"
CHANNEL_BUTTON = "📣 KÊNH THÔNG BÁO"


def demo_qr_payload(rid, amount):
    # Plain text, never a bank account, payment deep link, or recipient.
    return f"MAX88 DEMO ONLY | REF {rid} | {amount} VND SIMULATED | NO PAYMENT"


def demo_qr_png(rid, amount):
    """Create a scannable, visibly marked non-payment QR slip."""
    qr = QrCodeWidget(demo_qr_payload(rid, amount)).qr
    qr.make()
    modules = qr.modules
    unit, quiet = 10, 4
    qr_size = (len(modules) + quiet * 2) * unit
    width = max(440, qr_size + 40)
    height = qr_size + 172
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    title = ImageFont.load_default(size=27)
    subtitle = ImageFont.load_default(size=21)
    draw.rectangle((0, 0, width, 86), fill="#8f140c")
    draw.text((width//2, 28), "MAX88 DEMO", font=title, fill="#ffdc73", anchor="mm")
    draw.text((width//2, 62), "KHONG CHUYEN TIEN", font=subtitle, fill="white", anchor="mm")
    x0, y0 = (width-qr_size)//2, 91
    for y, row in enumerate(modules):
        for x, bit in enumerate(row):
            if bit:
                px, py = x0+(x+quiet)*unit, y0+(y+quiet)*unit
                draw.rectangle((px,py,px+unit-1,py+unit-1), fill="black")
    draw.text((width//2, qr_size+111), f"{fmt(amount)} VND DEMO | #{rid}", font=subtitle, fill="#681006", anchor="mm")
    draw.text((width//2, qr_size+143), "MO PHONG - NO PAYMENT", font=subtitle, fill="#681006", anchor="mm")
    output = io.BytesIO()
    img.save(output, format="PNG")
    return output.getvalue()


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
        channel = os.getenv("ANNOUNCEMENT_CHANNEL_URL", "").strip()
        parsed_channel = urlparse(channel)
        self.channel = channel if parsed_channel.scheme == "https" and parsed_channel.netloc == "t.me" and parsed_channel.path.strip("/") and not parsed_channel.query and not parsed_channel.fragment else ""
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
        rows = [[play, DEPOSIT_BUTTON], [WITHDRAW_BUTTON, "👤 Tài khoản"], ["🎁 Nhập code", "💬 Hỗ trợ"], [CHANNEL_BUTTON], ["📜 Lịch sử", "🏠 Menu"]]
        if uid == self.admin:
            rows += [["👥 /users", "📥 Duyệt nạp DEMO"], ["📤 Duyệt rút DEMO", "➕ Cộng điểm"], ["➖ Trừ điểm", "📢 Thông báo"], [UNLOCK_BUTTON, RESET_LOCK_BUTTON], ["👑 Bảng ADMIN"]]
        return {"keyboard": [[x if isinstance(x, dict) else {"text": x} for x in row] for row in rows],
                "resize_keyboard": True, "is_persistent": True}

    async def send_photo(self, chat, name, image, caption, keyboard):
        try:
            result = await self.client.post(
                f"https://api.telegram.org/bot{self.token}/sendPhoto",
                data={"chat_id":str(chat),"caption":caption,"reply_markup":json.dumps(keyboard,ensure_ascii=False)},
                files={"photo":(name,image,"image/png")},timeout=45)
            if not result.is_success or not result.json().get("ok"):
                raise TelegramError("Không gửi được ảnh DEMO.")
        except (httpx.HTTPError, ValueError):
            raise TelegramError("Không gửi được ảnh DEMO.") from None

    async def choose_deposit(self, uid):
        self.state.pop(uid, None)
        amounts = (10000,20000,50000,100000,200000,500000)
        buttons = [{"text":fmt(a)+" VND", "callback_data":f"demo_deposit:{a}"} for a in amounts]
        kb = {"inline_keyboard":[buttons[i:i+2] for i in range(0,len(buttons),2)] +
              [[{"text":"✏️ Nhập số tiền khác","callback_data":"demo_deposit_custom"}]]}
        await self.send(uid, "💰 NẠP TIỀN DEMO\nChọn số VND mô phỏng để nhận phiếu QR thử nghiệm miễn phí.\n" + NOTICE, kb)

    async def show_deposit_qr(self, uid, amount):
        rid = self.db.create_deposit_draft(uid, amount)
        kb = {"inline_keyboard":[[{"text":"✅ Xác nhận đã mô phỏng","callback_data":f"demo_confirm:{rid}"}],
                                 [{"text":"⬅ Chọn mệnh giá","callback_data":f"demo_back:{rid}"}],
                                 [{"text":"❌ Hủy phiếu","callback_data":f"demo_cancel:{rid}"}]]}
        caption = f"🧾 PHIẾU QR NẠP DEMO #{rid}\n💎 Số điểm mô phỏng: {fmt(amount)} VND\nQR chỉ chứa thông tin phiếu thử nghiệm. Không phải VietQR, không chuyển khoản.\nBấm xác nhận mô phỏng để gửi Admin duyệt."
        try:
            await self.send_photo(uid, "max88_demo_qr.png", demo_qr_png(rid,amount),caption,kb)
        except TelegramError:
            await self.send(uid, caption+"\n⚠️ Ảnh QR chưa gửi được; có thể xác nhận phiếu DEMO tại đây.", kb)

    async def choose_withdraw_wallet(self, uid, update=False):
        self.state.pop(uid, None)
        wallet = self.db.get_wallet(uid)
        if wallet and wallet_parts(wallet) and not update:
            await self.send(uid, f"🏦 TÀI KHOẢN MÔ PHỎNG ĐÃ LƯU\n{wallet_label(wallet)}\n\n{WITHDRAW_RULE}\n{NOTICE}", {"inline_keyboard":[
                [{"text":"✅ Dùng tài khoản mẫu này","callback_data":"demo_wallet_use"}],
                [{"text":"✏️ Cập nhật tài khoản DEMO","callback_data":"demo_wallet_update"}]]})
        else:
            self.state[uid]=("wallet_setup",)
            await self.send(uid,"🏦 LIÊN KẾT NGÂN HÀNG DEMO\n1️⃣ Nhập số tài khoản mẫu:\nGõ DEMO-ACCT-01, DEMO-ACCT-02 hoặc DEMO-ACCT-03.\nKhông nhập số tài khoản thật.\n"+WITHDRAW_RULE)

    @staticmethod
    def parse_demo_value(text,options):
        value=text.strip().casefold()
        for key,label in options.items():
            if value==key.casefold() or value==label.casefold():
                return key
        return None

    async def choose_demo_account(self,uid,key):
        if self.state.get(uid)!=("wallet_setup",) or key not in DEMO_WALLETS:
            raise Problem("Bước không còn hợp lệ. Bấm Rút tiền DEMO để bắt đầu lại.")
        self.state[uid]=("wallet_setup",key)
        await self.send(uid,"2️⃣ Nhập tên ngân hàng mô phỏng:\nGõ DEMO-A, DEMO-B hoặc DEMO-C. Không nhập ngân hàng thật.")

    async def choose_demo_bank(self,uid,account_key,bank_key):
        if self.state.get(uid)!=("wallet_setup",account_key) or account_key not in DEMO_WALLETS or bank_key not in DEMO_WALLETS:
            raise Problem("Bước không còn hợp lệ. Bấm Rút tiền DEMO để bắt đầu lại.")
        self.state[uid]=("wallet_setup",account_key,bank_key)
        await self.send(uid,"3️⃣ Nhập họ và tên chủ tài khoản mẫu:\nGõ Chủ ví mẫu DEMO-A, Chủ ví mẫu DEMO-B hoặc Chủ ví mẫu DEMO-C. Không nhập tên thật.")

    async def handle_wallet_text(self,uid,text):
        step=self.state.get(uid)
        if len(step)==1:
            key=self.parse_demo_value(text,DEMO_ACCOUNTS)
            if key is None:
                raise Problem("Mã tài khoản mẫu không hợp lệ. Nhập DEMO-ACCT-01, DEMO-ACCT-02 hoặc DEMO-ACCT-03.")
            await self.choose_demo_account(uid,key)
        elif len(step)==2:
            key=self.parse_demo_value(text,DEMO_BANKS)
            if key is None:
                raise Problem("Nhập tên ngân hàng mô phỏng DEMO-A, DEMO-B hoặc DEMO-C.")
            await self.choose_demo_bank(uid,step[1],key)
        elif len(step)==3:
            key=self.parse_demo_value(text,DEMO_OWNERS)
            if key is None:
                raise Problem("Nhập tên chủ ví mẫu DEMO-A, DEMO-B hoặc DEMO-C, không dùng tên thật.")
            await self.choose_demo_owner(uid,step[1],step[2],key)
        else:
            raise Problem("Bước không còn hợp lệ. Bấm Rút tiền DEMO để bắt đầu lại.")

    async def choose_demo_owner(self,uid,account_key,bank_key,owner_key):
        if self.state.get(uid)!=("wallet_setup",account_key,bank_key):
            raise Problem("Bước không còn hợp lệ. Bấm Rút tiền DEMO để bắt đầu lại.")
        wallet="|".join((account_key,bank_key,owner_key))
        self.db.set_wallet(uid,wallet)
        await self.send(uid,"✅ ĐÃ LƯU TÀI KHOẢN MÔ PHỎNG\n🏦 "+wallet_label(wallet)+"\n"+NOTICE)
        await self.ask_withdraw_amount(uid)

    async def ask_withdraw_amount(self,uid):
        self.state[uid]="withdraw"
        await self.send(uid,"💸 Nhập số VND muốn rút DEMO (tối thiểu 100.000).\n"+WITHDRAW_RULE+"\n"+NOTICE)

    async def show_withdraw_confirmation(self,uid,amount):
        wallet=self.db.get_wallet(uid)
        rid=self.db.create_draft(uid,"withdraw",amount,wallet)
        await self.send(uid,f"🔐 XÁC NHẬN RÚT DEMO #{rid}\n💎 Số điểm: {fmt(amount)} VND mô phỏng · Phí: 0 VND DEMO\n🏦 Tài khoản mẫu: {wallet_label(wallet)}\n\n{WITHDRAW_RULE}\nBấm xác nhận để kiểm tra điều kiện và gửi yêu cầu mô phỏng cho Admin.\n{NOTICE}",{"inline_keyboard":[
            [{"text":"✅ XÁC NHẬN DEMO","callback_data":f"demo_withdraw_confirm:{rid}"}],
            [{"text":"❌ HỦY","callback_data":f"demo_withdraw_cancel:{rid}"}]]})

    async def notify_request(self, uid, rid, kind, amount, destination=""):
        name="nạp" if kind=="deposit" else "rút"
        extra=f"\nTài khoản mẫu: {wallet_label(destination)}" if destination else ""
        if kind=="withdraw":
            extra+="\nĐiểm đã được giữ; sẽ hoàn lại nếu từ chối."
        await self.send(uid, f"✅ Yêu cầu {name} DEMO đã gửi\n🆔 Mã GD: #{rid}\n💎 {fmt(amount)} VND mô phỏng{extra}\nTrạng thái: Chờ duyệt\n{NOTICE}")
        if self.admin:
            try:
                await self.send(self.admin, f"📋 Yêu cầu {name} DEMO #{rid}\nID: {uid}\n{fmt(amount)} VND mô phỏng{extra}", {"inline_keyboard": [[{"text":"✅ Duyệt DEMO","callback_data":f"approve:{rid}"},{"text":"❌ Từ chối","callback_data":f"reject:{rid}"}]]})
            except TelegramError:
                LOG.warning("Không gửi được thông báo admin cho yêu cầu DEMO %s",rid)

    async def announcement_channel(self, uid):
        if self.channel:
            await self.send(uid,"📣 KÊNH THÔNG BÁO MAX88 DEMO\nCập nhật và thông báo về bản mô phỏng.",{"inline_keyboard":[[{"text":"Mở kênh thông báo DEMO","url":self.channel}]]})
        else:
            await self.send(uid,"📣 KÊNH THÔNG BÁO MAX88 DEMO\nAdmin chưa cấu hình kênh. Vui lòng liên hệ "+SUPPORT+".")

    async def welcome(self, uid):
        a = self.db.account(uid)
        caption = f"{WELCOME}\nChào mừng bạn đến MAX88!\n💎 Số dư: {fmt(a['balance'])} VND\n\n{NOTICE}\n🎮 Xác suất thắng DEMO: 95% mỗi lượt.\n🎁 Tân thủ: 50.000 VND mô phỏng (một lần).\n\n{GAME_RULE}\n{WITHDRAW_RULE}"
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
            lines += ["━━━━━━━━━━━━━━━━━━", f"{i}. {a['name']}", f"👤 @{a['username']}" if a["username"] else "👤 Chưa có username", f"🆔 ID: {a['uid']}", f"💎 Số dư: {fmt(a['balance'])} VND", f"🎮 Game: {'Admin đã mở khóa' if a['game_override'] else 'Đang khóa' if a['game_locked'] else 'Đang mở'}", f"💎 Tổng nạp DEMO đã duyệt: {fmt(a['demo_deposit_total'])} VND", "📋 LỊCH SỬ NẠP / RÚT / CỘNG DEMO:"]
            for row in a["credits"]:
                lines.append(f"✅ +{fmt(row['delta'])} VND | {row['created']} | {row['note']}")
            for row in a["requests"]:
                status = {"pending": "Chờ duyệt", "rejected": "Từ chối", "draft": "Chưa xác nhận DEMO", "cancelled": "Đã hủy", "approved": "Đã duyệt"}.get(row["status"], row["status"])
                lines.append(f"• {'Nạp' if row['kind']=='deposit' else 'Rút'} {fmt(row['amount'])} VND | {row['created']} | {status}" + (f" | Xử lý: {row['processed']}" if row["processed"] else "") + (f" | Lý do: {row['reason']}" if row["reason"] else ""))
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
        await self.send(uid, "👑 BẢNG ADMIN MAX88\n/users — tài khoản, lịch sử nạp/cộng DEMO\n/addpoints ID DIEM\n/trutien ID DIEM | LÝ DO\n/addcode CODE DIEM LUOT\n/delcode CODE\n/listcode\n/congnap ID DIEM (cộng DEMO)\n/thongbao NỘI DUNG\n/duyet ID_YEU_CAU\n/tuchoi ID_YEU_CAU | LÝ DO\n/mokhoa ID — Cho phép chơi vượt giới hạn DEMO\n/khoalai ID — Bỏ quyền mở khóa\n" + NOTICE, self.keyboard(uid))

    async def update_game_access(self,admin_uid,target,enabled):
        if admin_uid!=self.admin or self.admin==0:
            raise Problem("Chỉ Admin được cấp quyền.")
        account=self.db.set_game_override(target,enabled,admin_uid)
        status="Đã cấp quyền vượt giới hạn DEMO" if enabled else "Đã bỏ quyền vượt giới hạn DEMO"
        await self.send(admin_uid,f"✅ {status}.\nID: {target}\nTrạng thái game: {'KHÓA' if account['game_locked'] else 'MỞ'}")
        try:
            await self.send(target,f"🎮 {status}.\n{GAME_RULE}\n{NOTICE}")
        except TelegramError:
            await self.send(admin_uid,"⚠️ Đã lưu quyền nhưng không gửi được thông báo.")

    async def ask_rejection(self,uid,rid):
        if not any(r["id"]==rid for r in self.db.pending()):
            raise Problem("Yêu cầu không tồn tại hoặc đã xử lý.")
        self.state[uid]=("reject",rid)
        await self.send(uid,f"❌ TỪ CHỐI YÊU CẦU DEMO #{rid}\nNhập lý do từ chối (1–300 ký tự). Lý do sẽ gửi cho người dùng.\nGõ /cancel để hủy thao tác.")

    async def review(self, uid, rid, approved, reason=""):
        r = self.db.review(rid, approved, reason)
        status = "đã duyệt" if approved else "đã từ chối"
        name = "nạp" if r["kind"]=="deposit" else "rút"
        extra = f"\nLý do: {r['reason']}" if not approved else ""
        if not approved and r["kind"]=="withdraw" and r["held"]:
            extra+="\nĐiểm giữ đã hoàn lại."
        await self.send(uid, f"✅ Yêu cầu {name} DEMO #{rid} {status}.{extra}")
        try:
            await self.send(r["uid"], f"{'✅' if approved else '❌'} Yêu cầu {name} DEMO #{rid}: {status.upper()}\n💎 {fmt(r['amount'])} VND mô phỏng{extra}\nSố dư: {fmt(self.db.account(r['uid'])['balance'])} VND DEMO\n{NOTICE}")
        except TelegramError:
            await self.send(uid,"⚠️ Đã lưu kết quả nhưng chưa gửi được thông báo cho người dùng.")

    async def handle(self, update):
        cb = update.get("callback_query")
        if cb:
            uid = cb["from"]["id"]
            data = cb.get("data", "")
            await self.api("answerCallbackQuery", {"callback_query_id": cb["id"]})
            try:
                if uid == self.admin and data.startswith("approve:"):
                    self.state.pop(uid,None)
                    await self.review(uid,int(data.split(":")[1]),True)
                elif uid == self.admin and data.startswith("reject:"):
                    await self.ask_rejection(uid,int(data.split(":")[1]))
                elif cb.get("message",{}).get("chat",{}).get("type") == "private" and cb.get("message",{}).get("chat",{}).get("id") == uid:
                    if data == "demo_deposit_custom":
                        self.state[uid] = "deposit"
                        await self.send(uid, "Nhập số VND mô phỏng (10.000–1.000.000).")
                    elif data.startswith("demo_deposit:"):
                        self.state.pop(uid,None)
                        await self.show_deposit_qr(uid,int(data.split(":")[1]))
                    elif data.startswith("demo_confirm:"):
                        self.state.pop(uid,None)
                        rid = int(data.split(":")[1])
                        draft = self.db.confirm_deposit(uid,rid)
                        await self.notify_request(uid,rid,"deposit",draft["amount"])
                    elif data.startswith("demo_cancel:"):
                        self.db.cancel_deposit(uid,int(data.split(":")[1]))
                        await self.send(uid,"Đã hủy phiếu QR DEMO.")
                    elif data.startswith("demo_back:"):
                        self.db.cancel_deposit(uid,int(data.split(":")[1]))
                        await self.choose_deposit(uid)
                    elif data=="demo_wallet_update":
                        await self.choose_withdraw_wallet(uid,update=True)
                    elif data=="demo_wallet_use":
                        if not self.db.get_wallet(uid):
                            raise Problem("Chưa có ví DEMO.")
                        await self.ask_withdraw_amount(uid)
                    elif data=="demo_wallet_cancel":
                        if isinstance(self.state.get(uid),tuple) and self.state[uid][0]=="wallet_setup":
                            self.state.pop(uid,None)
                            await self.send(uid,"Đã hủy liên kết tài khoản mẫu.")
                    elif data.startswith(("demo_wallet_acct:","demo_wallet_bank:","demo_wallet_owner:","demo_wallet:")):
                        # Old inline buttons lead into the typed demo-only flow.
                        await self.choose_withdraw_wallet(uid,update=True)
                    elif data.startswith("demo_withdraw_confirm:"):
                        rid=int(data.split(":")[1])
                        draft=self.db.confirm_request(uid,rid,"withdraw")
                        self.state.pop(uid,None)
                        await self.notify_request(uid,rid,"withdraw",draft["amount"],draft["destination"])
                    elif data.startswith("demo_withdraw_cancel:"):
                        self.db.cancel_request(uid,int(data.split(":")[1]),"withdraw")
                        self.state.pop(uid,None)
                        await self.send(uid,"Đã hủy yêu cầu rút DEMO.")
            except (ValueError, Problem) as e:
                await self.send(uid, "⚠️ "+str(e) if isinstance(e, Problem) else "Mã yêu cầu không hợp lệ.")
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
        # Selecting a menu action cancels a previous text-input prompt.
        menu_actions = {"🏠 Menu","🎲 Chơi Game",DEPOSIT_BUTTON,WITHDRAW_BUTTON,"📥 Nạp DEMO","📤 Rút DEMO","💰 Nạp tiền","💸 Rút tiền","👤 Tài khoản","🎁 Nhập code","💬 Hỗ trợ",CHANNEL_BUTTON,"📣 KÊNH THÔNG BÁO RÚT TIỀN","📜 Lịch sử","👥 /users","📥 Duyệt nạp DEMO","📤 Duyệt rút DEMO","👑 Bảng ADMIN","➕ Cộng điểm","➖ Trừ điểm","📢 Thông báo",UNLOCK_BUTTON,RESET_LOCK_BUTTON}
        if text in menu_actions:
            self.state.pop(uid,None)
        try:
            if command in ("/start", "/menu") or text == "🏠 Menu":
                self.state.pop(uid, None)
                await self.welcome(uid)
            elif text == "🎲 Chơi Game":
                if a["game_locked"]:
                    await self.send(uid, GAME_RULE+"\nGame đang khóa. Liên hệ "+SUPPORT+".")
                elif self.url:
                    await self.send(uid, "Mở MAX88 DEMO để chơi.", {"inline_keyboard": [[{"text": "🎮 Chơi Game", "web_app": {"url": self.url}}]]})
                else:
                    await self.send(uid, "Mini App chưa có URL HTTPS. Admin cần cài MINI_APP_URL.")
            elif command == "/account" or text == "👤 Tài khoản":
                await self.send(uid, f"👤 TÀI KHOẢN\nID: {uid}\n💎 Số dư: {fmt(a['balance'])} VND\n🎁 Code đã dùng: {a['used_codes']}\n🎮 Game: {'Đã khóa' if a['game_locked'] else 'Đang mở'}\n💎 Nạp DEMO đã duyệt: {fmt(a['demo_deposit_total'])} VND mô phỏng\n{WITHDRAW_RULE}\n{NOTICE}")
            elif text == "💬 Hỗ trợ" or command == "/help":
                await self.send(uid, f"💬 Hỗ trợ MAX88: {SUPPORT}\n{NOTICE}", {"inline_keyboard": [[{"text": "Liên hệ hỗ trợ", "url": "https://t.me/hotromax88"}]]})
            elif text in (CHANNEL_BUTTON, "📣 KÊNH THÔNG BÁO RÚT TIỀN"):
                self.state.pop(uid,None)
                await self.announcement_channel(uid)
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
            elif text in (DEPOSIT_BUTTON, "📥 Nạp DEMO", "💰 Nạp tiền") or command == "/nap":
                await self.choose_deposit(uid)
            elif text in (WITHDRAW_BUTTON, "📤 Rút DEMO", "💸 Rút tiền") or command == "/rut":
                await self.choose_withdraw_wallet(uid)
            elif admin and (command == "/users" or text == "👥 /users"):
                await self.users(uid)
            elif admin and text in ("📥 Duyệt nạp DEMO", "📤 Duyệt rút DEMO"):
                await self.review_list(uid, "deposit" if text.startswith("📥") else "withdraw")
            elif admin and (command == "/admin" or text == "👑 Bảng ADMIN"):
                await self.admin_help(uid)
            elif admin and text in (UNLOCK_BUTTON,RESET_LOCK_BUTTON):
                self.state[uid]="unlock_game" if text==UNLOCK_BUTTON else "reset_game_lock"
                await self.send(uid,"Nhập ID Telegram của người chơi DEMO.")
            elif admin and (command in ("/mokhoa","/khoalai") or (not text.startswith("/") and self.state.get(uid) in ("unlock_game","reset_game_lock"))):
                enabled=command=="/mokhoa" or (not text.startswith("/") and self.state[uid]=="unlock_game")
                target=int(args if text.startswith("/") else text)
                await self.update_game_access(uid,target,enabled)
                self.state.pop(uid,None)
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
            elif command == "/cancel":
                self.state.pop(uid,None)
                await self.send(uid,"Đã hủy thao tác đang nhập.")
            elif admin and command == "/duyet":
                await self.review(uid,int(args),True)
                self.state.pop(uid,None)
            elif admin and command == "/tuchoi":
                rid,sep,reason=args.partition("|")
                if sep:
                    await self.review(uid,int(rid),False,reason)
                    self.state.pop(uid,None)
                else:
                    await self.ask_rejection(uid,int(rid))
            elif admin and not text.startswith("/") and isinstance(self.state.get(uid),tuple) and self.state[uid][0]=="reject":
                await self.review(uid,self.state[uid][1],False,text)
                self.state.pop(uid,None)
            elif not text.startswith("/") and isinstance(self.state.get(uid),tuple) and self.state[uid][0]=="wallet_setup":
                await self.handle_wallet_text(uid,text)
            elif not text.startswith("/") and self.state.get(uid) in ("deposit", "withdraw"):
                kind = self.state[uid]
                amount = int(text.replace(".", "").replace(",", ""))
                if kind == "deposit":
                    await self.show_deposit_qr(uid, amount)
                else:
                    await self.show_withdraw_confirmation(uid,amount)
                self.state.pop(uid,None)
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
