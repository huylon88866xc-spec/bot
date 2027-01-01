"""Verify Telegram Mini App initData server-side. Never trust initDataUnsafe."""
import hashlib, hmac, json, time
from urllib.parse import parse_qsl


def verify_init_data(init_data, token, now=None):
    if not token or not init_data or len(init_data) > 16384:
        raise ValueError("Thiếu xác thực Telegram.")
    pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True, max_num_fields=30)
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValueError("Dữ liệu xác thực bị trùng.")
    given = values.pop("hash", "")
    check = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    digest = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(digest, given):
        raise ValueError("Chữ ký Telegram không hợp lệ.")
    t = time.time() if now is None else now
    if not -60 <= t - int(values["auth_date"]) <= 86400:
        raise ValueError("Phiên Telegram hết hạn; hãy mở lại ứng dụng.")
    user = json.loads(values["user"])
    if not isinstance(user, dict) or type(user.get("id")) != int or not 0 < user["id"] < 2**63:
        raise ValueError("Tài khoản Telegram không hợp lệ.")
    return user
