"""Run from MAX88_CHAY_CHUNG: python -m unittest discover -s tests -v"""
import hashlib, hmac, json, os, pathlib, sys, tempfile, time, unittest, uuid
from unittest.mock import patch
import asyncio, threading
from urllib.parse import urlencode, urlparse, parse_qs

ROOT=pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
TEMP=tempfile.TemporaryDirectory()
os.environ["DB_PATH"]=str(pathlib.Path(TEMP.name)/"api.sqlite")
os.environ["BOT_TOKEN"]="123456:test-token-not-real"
os.environ["ADMIN_ID"]="999"
os.environ["MINI_APP_URL"]="https://max88-demo.example/"
os.environ["DISABLE_POLLING"]="1"
from store import Store, GAMES, POOLS, Problem, is_win, simulate
from auth import verify_init_data
from telegram_bot import TelegramBot
from main import app, db
from fastapi.testclient import TestClient

USER={"id":123456789,"first_name":"Test","username":"demo"}
TOKEN=os.environ["BOT_TOKEN"]
def signed(user=USER, date=None):
    values={"auth_date":str(int(time.time() if date is None else date)),"user":json.dumps(user,separators=(",",":")),"query_id":"demo-q","signature":"test-signature"}
    check="\n".join(f"{k}={v}" for k,v in sorted(values.items()))
    secret=hmac.new(b"WebAppData",TOKEN.encode(),hashlib.sha256).digest()
    values["hash"]=hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
    return urlencode(values)
class DemoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=Store(str(pathlib.Path(self.tmp.name)/"test.sqlite"))
        self.uid=USER["id"]
        self.store.ensure(USER)
    def tearDown(self):
        self.tmp.cleanup()
    def test_bonus_one_time(self):
        self.assertEqual(self.store.ensure(USER)["balance"],50000)
        self.assertEqual(self.store.ensure(USER)["used_codes"],1)
    def test_all_games_95_boundary(self):
        for g,choices in GAMES.items():
            for c in choices:
                for value,win in ((0,True),(94,True),(95,False),(99,False)):
                    with patch("store.secrets.randbelow",return_value=value):
                        r=simulate(g,c,10000)
                        self.assertEqual(r["won"],win,(g,c,value))
                        self.assertEqual(is_win(g,c,tuple(r["outcome"])),win)
                        self.assertEqual(r["profit"]>0,win)
                self.assertTrue(all(POOLS[g,c]))
    def test_realized_win_rate(self):
        for g,choices in GAMES.items():
            wins=sum(simulate(g,choices[0],10000)["won"] for _ in range(4000))
            self.assertTrue(.93<=wins/4000<=.97, (g,wins))
    def test_idempotent_round(self):
        rid=str(uuid.uuid4())
        a=self.store.play(self.uid,"taixiu","Tài",10000,rid)
        b=self.store.play(self.uid,"taixiu","Tài",10000,rid)
        self.assertEqual(a,b)
        self.assertEqual(len(self.store.history(self.uid)),1)
        self.assertEqual(self.store.account(self.uid)["balance"],a["balance"])
        with self.assertRaises(Problem):self.store.play(self.uid,"taixiu","Xỉu",10000,rid)
        with self.assertRaises(Problem):self.store.play(self.uid,"taixiu","Tài",1000000,str(uuid.uuid4()))
    def test_demo_credit_and_giftcode(self):
        rid=self.store.make_request(self.uid,"deposit",20000)
        self.store.review(rid,True)
        with self.assertRaises(Problem):self.store.review(rid,True)
        self.assertEqual(self.store.account(self.uid)["balance"],70000)
        self.store.adjust(self.uid,1000,"test")
        rows=self.store.users_detailed()[0]["credits"]
        self.assertEqual([r["delta"] for r in rows],[1000,20000])
        self.store.add_code("LUCKY",5000,1)
        self.store.redeem(self.uid,"LUCKY")
        with self.assertRaises(Problem):self.store.redeem(self.uid,"LUCKY")
        rid=self.store.make_request(self.uid,"withdraw",20000)
        self.store.review(rid,True)
        self.assertEqual(self.store.account(self.uid)["balance"],56000)
    def test_launch_capability(self):
        keyboard=TelegramBot(self.store,TOKEN).keyboard(self.uid)
        button=keyboard["keyboard"][0][0]
        self.assertEqual(button["text"],"🎲 Chơi Game")
        launch=parse_qs(urlparse(button["web_app"]["url"]).query)["launch"][0]
        self.assertEqual(self.store.account_from_launch(launch)["uid"],self.uid)
        new=self.store.issue_launch(self.uid)
        with self.assertRaises(Problem):self.store.account_from_launch(launch)
        self.assertEqual(self.store.account_from_launch(new)["uid"],self.uid)
    def test_hmac(self):
        self.assertEqual(verify_init_data(signed(),TOKEN),USER)
        with self.assertRaises(ValueError):verify_init_data(signed().replace("demo-q","fake"),TOKEN)
        with self.assertRaises(ValueError):verify_init_data(signed(date=time.time()-86500),TOKEN)
    def test_railway_domain(self):
        with patch.dict(os.environ, {"MINI_APP_URL": "", "RAILWAY_PUBLIC_DOMAIN": "max88-demo.example"}, clear=False):
            bot=TelegramBot(self.store,TOKEN)
            self.assertEqual(bot.url,"https://max88-demo.example")
        with patch.dict(os.environ, {"MINI_APP_URL": "https://custom.example", "RAILWAY_PUBLIC_DOMAIN": "max88-demo.example"}, clear=False):
            self.assertEqual(TelegramBot(self.store,TOKEN).url,"https://custom.example")

    def test_web_and_api_same_app(self):
        with TestClient(app) as client:
            page=client.get("/")
            self.assertEqual(page.status_code,200)
            self.assertIn("MAX88",page.text)
            self.assertEqual(page.headers["referrer-policy"],"no-referrer")
            self.assertEqual(page.headers["cache-control"],"no-store")
            for asset in ("app.js","style.css","max88_banner.png"):
                self.assertEqual(client.get("/static/"+asset).status_code,200)
            self.assertEqual(client.get("/health").status_code,200)
            r=client.post("/api/play",content=b"x"*4097)
            self.assertEqual(r.status_code,413)

    def test_polling_and_web_share_lifespan(self):
        started, stopped = threading.Event(), threading.Event()
        class FakeBot:
            async def run(self):
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()
        with patch.dict(os.environ, {"DISABLE_POLLING": "0"}):
            with patch("main.TelegramBot", return_value=FakeBot()):
                with TestClient(app) as client:
                    self.assertTrue(started.wait(2))
                    self.assertEqual(client.get("/").status_code, 200)
                    self.assertEqual(client.get("/health").status_code, 200)
                self.assertTrue(stopped.wait(2))

    def test_api_and_identity(self):
        with TestClient(app) as client:
            self.assertEqual(client.get("/api/me").status_code,401)
            headers={"X-Telegram-Init-Data":signed()}
            account=client.get("/api/me",headers=headers).json()
            self.assertEqual(account["uid"],self.uid)
            launch=db.issue_launch(self.uid)
            self.assertEqual(client.get("/api/me",headers={"X-Max88-Launch":launch}).json()["uid"],self.uid)
            bet={"game":"baucua","choice":"Cua","stake":10000,"request_id":str(uuid.uuid4())}
            r=client.post("/api/play",headers=headers,json=bet)
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(client.post("/api/play",headers=headers,json=bet).json(),r.json())
            self.assertEqual(client.get("/api/me",headers=headers).json()["balance"],r.json()["balance"])
            self.assertEqual(len(client.get("/api/history",headers=headers).json()["rounds"]),1)
            self.assertEqual(client.post("/api/play",headers=headers,json={**bet,"stake":-1}).status_code,400)
            self.assertEqual(client.get("/api/me",headers={"X-Max88-Launch":"invalid"}).status_code,401)
if __name__=="__main__":unittest.main()
