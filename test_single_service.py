"""Integration test of the single service; uses a fake token and no Telegram network."""
import pathlib, os, subprocess, tempfile, time, json, hashlib, hmac, uuid, sys, socket
from urllib.parse import urlencode
import httpx
def get(*args, **kwargs): return httpx.get(*args, trust_env=False, **kwargs)
def post(*args, **kwargs): return httpx.post(*args, trust_env=False, **kwargs)

ROOT=pathlib.Path(__file__).resolve().parents[1]
def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]
def run():
    with tempfile.TemporaryDirectory() as tmp:
        token="123456:fake-test-token"
        port=free_port()
        dbpath=str(pathlib.Path(tmp)/"demo.sqlite3")
        env={**os.environ,"BOT_TOKEN":token,"DISABLE_POLLING":"1","DB_PATH":dbpath,"PORT":str(port)}
        service=subprocess.Popen([sys.executable,"main.py"],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            url=f"http://127.0.0.1:{port}"
            for _ in range(80):
                try:
                    if get(url+"/health",timeout=.25).status_code==200:break
                except httpx.HTTPError:pass
                time.sleep(.1)
            else:raise AssertionError("Service did not start")
            d={"auth_date":str(int(time.time())),"user":json.dumps({"id":777,"first_name":"Test"}),"query_id":"demo"}
            secret=hmac.new(b"WebAppData",token.encode(),hashlib.sha256).digest()
            d["hash"]=hmac.new(secret,"\n".join(f"{k}={v}" for k,v in sorted(d.items())).encode(),hashlib.sha256).hexdigest()
            headers={"X-Telegram-Init-Data":urlencode(d)}
            assert get(url+"/").status_code==200
            assert get(url+"/static/app.js").status_code==200
            assert get(url+"/static/style.css").status_code==200
            assert get(url+"/static/max88_banner.png").content==(ROOT/"static"/"max88_banner.png").read_bytes()
            assert get(url+"/api/me").status_code==401
            a=get(url+"/api/me",headers=headers).json()
            assert a["balance"]==50000
            for game,choice in [("taixiu","Tài"),("xocdia","Chẵn"),("baucua","Cua")]:
                bet={"game":game,"choice":choice,"stake":10000,"request_id":str(uuid.uuid4())}
                r=post(url+"/api/play",headers=headers,json=bet)
                assert r.status_code==200,r.text
                data=r.json()
                assert post(url+"/api/play",headers=headers,json=bet).json()==data
                assert get(url+"/api/me",headers=headers).json()["balance"]==data["balance"]
            assert len(get(url+"/api/history",headers=headers).json()["rounds"])==3
            sys.path.insert(0,str(ROOT))
            from store import Store
            key=Store(dbpath).issue_launch(777)
            h={"X-Max88-Launch":key}
            assert get(url+"/api/me",headers=h).json()["uid"]==777
            assert get(url+"/api/me",headers={"X-Max88-Launch":"fake"}).status_code==401
            print("PASS: one running service, static assets, Telegram auth, keyboard launch, all 3 games, history and synchronized balance.")
        finally:
            service.terminate();service.wait(timeout=10)
if __name__=="__main__":run()
