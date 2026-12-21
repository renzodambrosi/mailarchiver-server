"""Use only with a disposable local Compose instance."""
import os,secrets,time
from instance import login,base,public

if public.hostname not in ("localhost","127.0.0.1","::1") or os.getenv("ALLOW_BENCHMARK")!="yes":
    raise RuntimeError("Set ALLOW_BENCHMARK=yes only for a local disposable stack")
admin=login(os.getenv("ADMIN_USER","admin"),os.environ["ADMIN_PASSWORD"])
users=[]
def fresh():
    name="batch-"+secrets.token_hex(5)
    password=secrets.token_urlsafe(16)
    url=base+"/manage/users"
    admin.post(url,json=dict(login=name,password=password)).raise_for_status()
    users.append(next(u["id"] for u in admin.get(url).json()["users"] if u["login"]==name))
    client=login(name,password)
    for _ in range(60):
        if client.get(base+"/desktop").ok: return client
        time.sleep(.5)
    raise RuntimeError("timeout")


def disable():
    for uid in users:
        admin.post(base+"/manage/users",json=dict(id=uid,enabled=False)).raise_for_status()
