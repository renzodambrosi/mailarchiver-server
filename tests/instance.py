"""Integration test for a DISPOSABLE Compose stack. Creates a disabled test user at end."""
import io
import os
import secrets
import tarfile
import time

import requests

base=os.environ["PUBLIC_URL"].rstrip("/")

def login(name,password):
    s=requests.Session()
    s.headers.update(Origin=base)
    assert s.post(base+"/auth/local",json=dict(login=name,password=password),allow_redirects=False).status_code==303
    return s


def main():
    admin=login(os.getenv("ADMIN_USER","admin"),os.environ["ADMIN_PASSWORD"])
    username="test-"+secrets.token_hex(6)
    pw=secrets.token_urlsafe(20)
    manage=base+"/manage/users"
    assert requests.get(base+"/api/folders").status_code==401
    assert admin.post(manage,headers={"Origin":"https://other.invalid"},json={}).status_code==403
    assert admin.post(manage,json=dict(login=username,password=pw)).ok
    uid=next(u["id"] for u in admin.get(manage).json()["users"] if u["login"]==username)
    client=login(username,pw)
    try:
        assert client.get(manage).status_code==403
        assert client.get(base+"/admin").status_code==403
        assert client.get(base+"/",headers={"User-Agent":"iPhone"},allow_redirects=False).headers["Location"]=="/mobile"
        for _ in range(40):
            if client.get(base+"/desktop").ok: break
            time.sleep(.5)
        def post(endpoint,**body):
            r=client.post(base+"/api/"+endpoint,json=body)
            r.raise_for_status()
            return r.json()
        assert post("search",q="")["total"]==0
        assert client.post(base+"/api/import/path",json=dict(root="1",path="../export")).status_code==400
        raw=f"From: a@example.test\r\nSubject: {username}\r\n\r\nTest\r\n".encode()
        archive=io.BytesIO()
        with tarfile.open(fileobj=archive,mode="w:gz") as t:
            content=b"From a@example.test Mon Jan 01 00:00:00 2024\n"+raw+b"\r\n"
            info=tarfile.TarInfo("Mail/test.mbox")
            info.size=len(content)
            t.addfile(info,io.BytesIO(content))
        data=archive.getvalue()
        meta=dict(name="mail.tgz",size=len(data),stamp=11,sample="test")
        key="uploads/"+post("uploads",**meta)["id"]
        upload=base+"/api/"+key+"?offset="
        assert client.put(upload+"0",data=data[:30]).ok
        assert admin.put(upload+"30",data=data[30:]).status_code==409
        assert client.put(upload+"0",data=data).status_code==409
        assert post("uploads",**meta)["offset"]==30
        assert client.put(upload+"30",data=data[30:]).ok
        path=post(key+"/finish")["path"]
        jid=post("import/path",root="1",path=path)["job_id"]
        for _ in range(60):
            job=client.get(base+f"/api/jobs/{jid}").json()
            if job["status"] in ("done","error"): break
            time.sleep(.5)
        assert job["status"]=="done",job["message"]
        for lang, access, count, bad_domain in (
            ("en", "Restricted access", "New 1", "Enter a valid domain"),
            ("it", "Accesso riservato", "nuove 1", "Indica un dominio valido"),
        ):
            client.cookies.set("archive_lang",lang)
            client.headers["Accept-Language"]="it" if lang=="en" else "en"
            assert client.get(manage).json()["detail"]==access
            err=client.post(base+"/api/accounts/discover",json={"domain":"invalid!"})
            assert err.json()["detail"]==bad_domain,err.text
            assert client.get(base+f"/api/jobs/{jid}").json()["message"].startswith(count)
            assert client.get(base+"/api/jobs").json()[0]["message"].startswith(count)
        print("OK gateway and worker language switching on the same job")
        assert post("search",q=username)["total"]==1
        assert admin.post(base+"/api/search",json={"q":username}).json()["total"]==0
        print("OK mobile, permissions, resume, TGZ, isolation")
    finally:
        assert admin.post(manage,json=dict(id=uid,enabled=False)).ok
        assert client.get(base+"/api/folders").status_code==401

if __name__=="__main__":
    main()
