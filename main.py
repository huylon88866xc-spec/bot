import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from pydantic import BaseModel, StrictInt, StrictStr
from store import Store, Problem
from auth import verify_init_data
from telegram_bot import TelegramBot
import uvicorn

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
# HTTP client URLs contain BOT_TOKEN. Do not log them.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
TOKEN = os.getenv("BOT_TOKEN", "")
db = Store()

async def settle_loop():
    while True:
        try:
            await asyncio.to_thread(db.settle_due)
        except Exception:
            logging.exception("Không thể kết toán phiên DEMO; sẽ thử lại.")
        await asyncio.sleep(1)


@asynccontextmanager
async def lifespan(app):
    settlement = asyncio.create_task(settle_loop())
    task = None
    if TOKEN and os.getenv("DISABLE_POLLING") != "1":
        task = asyncio.create_task(TelegramBot(db, TOKEN).run())
    elif not TOKEN:
        logging.warning("Chưa cấu hình BOT_TOKEN; chưa thể xác thực Telegram.")
    try:
        yield
    finally:
        settlement.cancel()
        if task:
            task.cancel()
        await asyncio.gather(*([settlement,task] if task else [settlement]),return_exceptions=True)

app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
ROOT = Path(__file__).resolve().parent
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


class SmallBetBody:
    """Reject oversized play requests before FastAPI parses JSON."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != "/api/play" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > 4096:
                return await JSONResponse({"detail": "Dữ liệu quá lớn."}, status_code=413)(scope, receive, send)
            if not message.get("more_body", False):
                break
        replayed = False

        async def replay():
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()
        return await self.app(scope, replay, send)


app.add_middleware(SmallBetBody)


@app.middleware("http")
async def response_headers(request: Request, call_next):
    result = await call_next(request)
    result.headers["Referrer-Policy"] = "no-referrer"
    result.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path == "/" or request.url.path.startswith("/api/"):
        result.headers["Cache-Control"] = "no-store"
    return result


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


def get_account(init_data, launch):
    try:
        if init_data:
            return db.ensure(verify_init_data(init_data, TOKEN))
        if launch and TOKEN:
            return db.account_from_launch(launch)
        raise ValueError("Missing auth")
    except (ValueError, KeyError, TypeError, Problem):
        raise HTTPException(401, "Hãy mở Mini App từ bot Telegram, hoặc mở lại phiên.") from None

@app.get("/health")
def health():
    return {"ok": True, "mode": "demo", "bot_configured": bool(TOKEN)}

@app.get("/api/me")
def me(x_telegram_init_data: str = Header(default=""), x_max88_launch: str = Header(default="")):
    return {"ok": True, **get_account(x_telegram_init_data, x_max88_launch)}

class Bet(BaseModel):
    game: StrictStr
    choice: StrictStr
    stake: StrictInt
    request_id: StrictStr
    round_id: StrictInt | None = None

@app.post("/api/play")
def play(bet: Bet, x_telegram_init_data: str = Header(default=""), x_max88_launch: str = Header(default="")):
    a = get_account(x_telegram_init_data, x_max88_launch)
    try:
        if str(uuid.UUID(bet.request_id)) != bet.request_id:
            raise ValueError()
    except ValueError:
        raise HTTPException(400, "Mã lượt chơi không hợp lệ.") from None
    if bet.round_id is None:
        raise HTTPException(409,"Phiên bản Mini App cũ. Hãy đóng rồi mở lại bằng /start.")
    try:
        return {"ok": True, **db.place_round_bet(a["uid"], bet.game, bet.choice, bet.stake, bet.request_id, bet.round_id)}
    except Problem as e:
        raise HTTPException(400, str(e)) from None

@app.get("/api/round")
def round_status(game: str, x_telegram_init_data: str = Header(default=""), x_max88_launch: str = Header(default="")):
    a=get_account(x_telegram_init_data,x_max88_launch)
    try:
        return {"ok":True,**db.round_state(a["uid"],game)}
    except Problem as e:
        raise HTTPException(400,str(e)) from None


@app.get("/api/history")
def history(x_telegram_init_data: str = Header(default=""), x_max88_launch: str = Header(default="")):
    a = get_account(x_telegram_init_data, x_max88_launch)
    return {"ok": True, "rounds": db.history(a["uid"])}

if __name__ == "__main__":
    uvicorn.run(app, host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", 8080)), access_log=False)
