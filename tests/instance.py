"""Integration test for a DISPOSABLE Compose stack. Creates a disabled test user at end."""
import io
import os
import secrets
import tarfile
import time

import requests
import hashlib
import re
from email.message import EmailMessage
from email.policy import SMTP
from urllib.parse import urlsplit, parse_qs

base=os.environ["PUBLIC_URL"].rstrip("/")

public=urlsplit(base)
prefix=public.path
origin=f"{public.scheme}://{public.netloc}"
lang_cookie="archive_lang"+("-"+hashlib.sha256(prefix.encode()).hexdigest()[:16] if prefix else "")

def login(name,password):
    s=requests.Session()
    s.headers.update(Origin=origin)
    assert s.post(base+"/auth/local",json=dict(login=name,password=password),allow_redirects=False).status_code==303
    assert all(c.path == prefix+"/" for c in s.cookies)
    return s


def main():
    admin=login(os.getenv("ADMIN_USER","admin"),os.environ["ADMIN_PASSWORD"])
    username="test-"+secrets.token_hex(6)
    pw=secrets.token_urlsafe(20)
    manage=base+"/manage/users"
    if prefix:
        landing=requests.get(base+"/desktop",allow_redirects=False)
        assert landing.headers["location"]==prefix+"/login?view=desktop"
    if requests.get(base+"/health").json()["keycloak"]:
        start=requests.get(base+"/auth/keycloak",allow_redirects=False)
        assert parse_qs(urlsplit(start.headers["location"]).query)["redirect_uri"]==[base+"/auth/callback"]
        assert all(c.path == prefix+"/" for c in start.cookies)
    assert requests.get(base+"/api/folders").status_code==401
    assert admin.post(manage,headers={"Origin":"https://other.invalid"},json={}).status_code==403
    assert admin.post(manage,json=dict(login=username,password=pw)).ok
    uid=next(u["id"] for u in admin.get(manage).json()["users"] if u["login"]==username)
    client=login(username,pw)
    try:
        assert client.get(manage).status_code==403
        assert client.get(base+"/admin").status_code==403
        assert client.get(base+"/",headers={"User-Agent":"iPhone"},allow_redirects=False).headers["Location"]==prefix+"/mobile"
        for _ in range(40):
            if client.get(base+"/desktop").ok: break
            time.sleep(.5)
        def post(endpoint,**body):
            r=client.post(base+"/api/"+endpoint,json=body)
            r.raise_for_status()
            return r.json()
        assert post("search",q="")["total"]==0
        assert client.post(base+"/api/import/path",json=dict(root="1",path="../export")).status_code==400
        mail=EmailMessage(policy=SMTP)
        mail["Subject"]=username
        mail["From"]="a@example.test"
        mail.set_content('<img src="cid:test-image">',subtype="html")
        mail.add_related(b"synthetic-image",maintype="image",subtype="png",cid="<test-image>")
        mail.add_attachment(br"{\rtf1\ansi Example}",maintype="application",subtype="rtf",filename="example.rtf")
        raw=mail.as_bytes()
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
            client.cookies.set(lang_cookie,lang,path=prefix+"/")
            client.headers["Accept-Language"]="it" if lang=="en" else "en"
            assert client.get(manage).json()["detail"]==access
            err=client.post(base+"/api/accounts/discover",json={"domain":"invalid!"})
            assert err.json()["detail"]==bad_domain,err.text
            assert client.get(base+f"/api/jobs/{jid}").json()["message"].startswith(count)
            assert client.get(base+"/api/jobs").json()[0]["message"].startswith(count)
        print("OK gateway and worker language switching on the same job")
        found=post("search",q=username)
        assert found["total"]==1
        mid=found["items"][0]["id"]
        assert post("search",q="^TEST-[a-f0-9]+$",q_regex=True)["total"]==1
        assert post("search",q="z"*600,q_regex=True)["total"]==0
        assert client.post(base+"/api/search",json={"q":"(?=abc)","q_regex":True}).status_code==400
        url=base+f"/api/emails/{mid}"
        part=next(x for x in client.get(url).json()["parts"] if x["filename"]=="example.rtf")
        preview=client.get(url+"/parts/"+part["path"]+"/preview")
        assert preview.status_code==200 and preview.content.startswith(b"\xff\xd8") and preview.headers["X-Pages"]=="1",preview.status_code
        entry=next(x for x in client.get(base+"/api/import/browse?root=1").json()["entries"] if x["name"]==path)
        delete=base+"/api/import/file"
        data=dict(path=path,root="1",token=entry["token"])
        assert admin.delete(delete,json=data).status_code==404
        assert client.delete(delete,json=dict(data,path="../x")).status_code==400
        assert client.delete(delete,json=dict(data,token="stale")).status_code==409
        assert client.delete(delete,json=data).ok
        assert client.delete(delete,json=data).status_code==404
        assert post("search",q=username)["total"]==1
        print("OK RE2, Office preview and isolated import removal")
        html=client.get(base+f"/api/emails/{mid}/html").text
        src=re.search(r'src="([^"]+)"',html)[1]
        assert src.startswith(prefix+f"/api/emails/{mid}/parts/"),src
        assert client.get(origin+src).content==b"synthetic-image"
        prefs=client.get(base+"/assets/preferences.js").text
        assert lang_cookie+"=" in prefs and "Path="+prefix+"/;" in prefs
        assert "__APP__" not in prefs
        if os.getenv("MS_REDIRECT_URI") == "":
            assert client.get(base+"/api/config").json()["ms_redirect_uri"]==base+"/api/oauth/ms/callback"
        assert admin.post(base+"/api/search",json={"q":username}).json()["total"]==0
        assert client.get(base+"/desktop").headers.get("content-type","").startswith("text/html")
        assert prefix+"/assets/preferences.js" in client.get(base+"/desktop").text
        assert admin.post(base+"/auth/logout",allow_redirects=False).headers["location"]==prefix+"/login"
        assert admin.get(base+"/api/jobs").status_code==401
        admin=login(os.getenv("ADMIN_USER","admin"),os.environ["ADMIN_PASSWORD"])
        print("OK mobile, permissions, resume, TGZ, isolation, logout",prefix)
    finally:
        assert admin.post(manage,json=dict(id=uid,enabled=False)).ok
        assert client.get(base+"/api/folders").status_code==401

if __name__=="__main__":
    main()
