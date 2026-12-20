"""Integration with an unmodified portable Light binary. Use a disposable stack."""
import io,os,shutil,sqlite3,subprocess,sys,tempfile,time,socket
from pathlib import Path
import requests,base64

"""Integration suite for a disposable server, using synthetic data only."""
import gzip, io, os, secrets, time, zipfile, tarfile
from instance import login,base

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

def api(path,body=None):
    r=s.request("GET" if body is None else "POST",base+"/api/"+path,json=body)
    assert r.ok,(path,r.status_code,r.text[:220])
    return r.json()

def done(j,status="done"):
    for _ in range(150):
        row=api(f"jobs/{j}")
        assert row["status"]!="error",row["message"]
        if row["status"]==status:return row
        time.sleep(.4)
    raise AssertionError(row["message"])

def upload(name,data,password="",**fields):
    meta=api("uploads",dict(name=name,stamp=time.time(),size=len(data),sample="scenario"))
    key="uploads/"+meta["id"]
    for i in range(0,len(data),meta["chunk"]):
        s.put(base+"/api/"+key+"?offset="+str(i),data=data[i:i+meta["chunk"]]).raise_for_status()
    path=api(key+"/finish",{})["path"]
    return api("import/path",dict(root="1",path=path,backup_password=password,**fields))["job_id"]
try:
    s=fresh()
    raw=b"From: a@example.test\r\nSubject: Sunflower\r\nContent-Type: multipart/mixed; boundary=test\r\n\r\n--test\r\nContent-Type: text/plain\r\n\r\nExample message\r\n--test\r\nContent-Type: text/plain\r\nContent-Disposition: attachment; filename=proof.txt\r\n\r\nWatermelon\r\n--test--\r\n"
    payload=base64.b64encode(b"fixture"*700)
    part=b'--test\r\nContent-Type: application/octet-stream\r\nContent-Disposition: attachment; filename=demo.bin\r\nContent-Transfer-Encoding: base64\r\n\r\n'+b"\r\n".join(payload[i:i+76] for i in range(0,len(payload),76))+b"\r\n"
    raw=raw.replace(b"--test--",part*2+b"--test--")
    raw=b"X-Gmail-Labels: Inbox\r\nX-Received: by 2002:db8::1; Wed, 10 Dec 2025 12:00:00 +0000\r\n"+raw
    aid=api("accounts",dict(name="Fake",username="test",password="demo",provider="gmail",host="imap.gmail.com",enabled=False))["id"]
    done(upload("mail.eml",raw,vfolder="Cartella à"))
    done(upload("other.eml",b"From: a@example.test\r\nSubject: Other\r\n\r\nText",vfolder="Cartella à"))
    def link(**extra):
        return done(api(f"accounts/{aid}/takeout",dict(username="test",folder="Cartella à",**extra))["job_id"])
    preview=link()
    print(preview["result"])
    assert preview["result"]["count"]==1 and preview["result"]["scanned"]==2
    assert not api("accounts")[0].get("takeout_cursor_at")
    assert preview["result"]["since"].startswith("2025-12-08")
    link(preview=preview["id"],confirm=True,since="2025-12-07T10:00:00Z")
    assert api("accounts")[0]["takeout_cursor_at"].startswith("2025-12-07")
    assert api("search",dict(q="Sunflower"))["total"]==1
    assert s.post(base+f"/api/accounts/{aid}/takeout",json=dict(username="test",folder="Cartella à",preview=preview["id"],confirm=True)).status_code==409
    print("Existing Takeout OK")
finally:
    for uid in users:
        admin.post(base+"/manage/users",json=dict(id=uid,enabled=False)).raise_for_status()
