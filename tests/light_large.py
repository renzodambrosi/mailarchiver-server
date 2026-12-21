"""Integration with a disposable Compose stack. Set LIGHT_TEST_MIB=1025 to exceed a bytea."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile
import time
import zlib

from instance import login,base

admin=login(os.getenv("ADMIN_USER","admin"),os.environ["ADMIN_PASSWORD"])
name="large-"+secrets.token_hex(5)
password=secrets.token_urlsafe(16)
admin.post(base+"/manage/users",json=dict(login=name,password=password)).raise_for_status()
uid=next(u["id"] for u in admin.get(base+"/manage/users").json()["users"] if u["login"]==name)
s=login(name,password)
url=base+"/api/"

def api(route,data=None):
    r=s.request("GET" if data is None else "POST",url+route,json=data)
    assert r.ok,(route,r.status_code,r.text[:200])
    return r.json()

def done(jid):
    for _ in range(600):
        j=api(f"jobs/{jid}")
        assert j["status"]!="error",j["message"]
        if j["status"]=="done":
            return j["result"]
        time.sleep(.5)
    raise RuntimeError("timeout")

try:
    for _ in range(60):
        if s.get(base+"/desktop").ok:break
        time.sleep(.5)
    mb=int(os.getenv("LIGHT_TEST_MIB","36"))
    head=(b"Subject: LongSnapshot\r\nFrom: a@example.test\r\nContent-Type: multipart/mixed; boundary=Z\r\n\r\n"
          b"--Z\r\nContent-Type: text/plain\r\n\r\nTest\r\n--Z\r\nContent-Type: application/octet-stream\r\n"
          b"Content-Disposition: attachment; filename=large.bin\r\nContent-Transfer-Encoding: binary\r\n\r\n")
    tail=b"\r\n--Z--\r\n"
    h=hashlib.sha256(head)
    z=zlib.compressobj(1)
    compressed=bytearray(z.compress(head))
    block=b"x"*1048576
    for _ in range(mb):
        h.update(block)
        compressed.extend(z.compress(block))
    h.update(tail)
    compressed.extend(z.compress(tail)+z.flush())
    size=mb*len(block)+len(head)+len(tail)
    with tempfile.TemporaryDirectory() as work:
        path=Path(work)/"snapshot.sqlite"
        with sqlite3.connect(path) as db:
            schema=Path("app/mailarchive/light_schema.sql").read_text()
            db.executescript(schema[:schema.index("CREATE VIRTUAL")]+schema[schema.index("CREATE TABLE IF NOT EXISTS accounts"):])
            db.execute("INSERT INTO emails(id,raw_size,raw_sha256,skel,imported_at) VALUES(1,?,?,?,1234567890)",(size,h.hexdigest(),compressed))
            db.execute("INSERT INTO filters(name,enabled,actions,created_at) VALUES('group',1,?,1234567890)",
                       (json.dumps([dict(type="assign",params=dict(folder="TestBatch"))]),))
            db.execute("INSERT INTO filters(name,enabled,created_at) VALUES('off',0,1234567890)")
            db.execute("INSERT INTO jobs(id,type,status,created_at) VALUES(1,'import_path','waiting',1234567890)")
            db.execute("INSERT INTO jobs(id,type,status,created_at) VALUES(2,'imap_delete','queued',1234567890)")
            db.execute("INSERT INTO sync_members(job_id,email_id) VALUES(1,1)")
        blob=path.read_bytes()
    meta=api("uploads",dict(name="example.sqlite",stamp=time.time(),size=len(blob),sample="large"))
    route="uploads/"+meta["id"]
    for i in range(0,len(blob),meta["chunk"]):
        s.put(url+route+"?offset="+str(i),data=blob[i:i+meta["chunk"]]).raise_for_status()
    path=api(route+"/finish",{})["path"]
    assert s.post(url+"light",json=dict(path=path,restore_filters=True)).status_code==400
    result=done(api("light",dict(path=path,restore_filters=True,confirm_filters=True))["job_id"])
    print("Imported",size,result)
    assert result["pending_jobs"]==2 and result["active_filters"]==1
    item=api("search",dict(q="LongSnapshot"))["items"][0]
    with s.get(url+f"emails/{item['id']}/eml",stream=True) as resp:
        resp.raise_for_status()
        digest=hashlib.sha256()
        for data in resp.iter_content(1048576):digest.update(data)
        assert h.digest()==digest.digest()
    print("EML SHA-256 OK",size)
    with s.get(url+f"emails/{item['id']}/parts/2",stream=True) as resp:
        resp.raise_for_status()
        length=0
        for data in resp.iter_content(1048576):
            assert data == b"x" * len(data), (length, len(data), data[:20], data[-20:])
            length+=len(data)
        assert length==mb*len(block)
    print("Attachment download OK",length)
    rows=[r for r in api("jobs") if r["type"]=="light_pending"]
    assert sorted(r["status"] for r in rows)==["held","waiting"]
    snapshot=done(api("export",dict(format="sqlite",pending=True,keep_filters=True))["job_id"])
    with tempfile.TemporaryDirectory() as work:
        dbfile=Path(work)/"saved.sqlite"
        dbfile.write_bytes(s.get(url+"exports/"+snapshot["file"]).content)
        with sqlite3.connect(dbfile) as check:
            assert check.execute("SELECT enabled FROM filters WHERE name='group'").fetchone()==(1,)
            assert check.execute("SELECT count(*) FROM jobs WHERE status='waiting'").fetchone()==(1,)
            assert check.execute("SELECT count(*) FROM sync_members").fetchone()==(1,)
            assert check.execute("SELECT status FROM jobs WHERE type='imap_delete'").fetchone()==("held",)
    print("Reverse migration OK")
    held=next(r for r in rows if r["status"]=="held")
    recovery=f"jobs/{held['id']}/recover"
    assert s.post(url+recovery,json=dict(action="restart",confirm=True)).status_code==400
    api(recovery,dict(action="close"))
    waiting=next(r for r in rows if r["status"]=="waiting")
    route=f"jobs/{waiting['id']}/filters/"
    for _ in range(120):
        r=s.post(url+route+"preview",json={})
        if r.ok:break
        assert r.status_code==409,r.text
        time.sleep(.5)
    preview=r.json()
    assert len(preview["items"])==1 and preview["items"][0]["count"]==1,preview
    api(route+"apply",dict(token=preview["token"]))
    done(waiting["id"])
    assert api("search",dict(vfolder="TestBatch"))["total"]==1
    print("Pending tasks and active/disabled filters OK")
    again=done(api("light",dict(path=path,restore_pending=False))["job_id"])
    assert again["duplicates"]==1 and not again["pending_jobs"] and not again["active_filters"]
    formats=("backup","sqlite")
    if size < 64*1024**2:
        formats+=("tgz","mbox","mbox.gz","eml-folders","mbox-folders")
    for fmt in formats:
        exported=done(api("export",dict(format=fmt))["job_id"])
        assert exported["file"]
        print("Export OK",fmt)
        if fmt=="backup":
            result=done(api("exports/import",dict(name=exported["file"]))["job_id"])
            assert result["duplicates"]==1 and result["errors"]==0,result
            print("Stream restore OK",size)
finally:
    admin.post(base+"/manage/users",json=dict(id=uid,enabled=False)).raise_for_status()
