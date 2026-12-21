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

def upload(name,data,password="",restore_filters=False):
    meta=api("uploads",dict(name=name,stamp=time.time(),size=len(data),sample="scenario"))
    key="uploads/"+meta["id"]
    for i in range(0,len(data),meta["chunk"]):
        s.put(base+"/api/"+key+"?offset="+str(i),data=data[i:i+meta["chunk"]]).raise_for_status()
    path=api(key+"/finish",{})["path"]
    return api("import/path",dict(root="1",path=path,cache_stream=True,backup_password=password,restore_filters=restore_filters))["job_id"]

try:
    s=fresh()
    defaults=dict(backup=0,verify=0,keep=3,reserve=256,limit=100)
    assert api("protection")==dict(defaults,alerts=[],low=False)
    assert api("protection",dict(defaults,reserve=1000000))["reserve"]==1000000
    assert api("protection")["low"]
    api("protection",defaults)
    print("Protection settings OK")
    assert api("accounts/discover",dict(domain="gmail.com"))[0]["host"]=="imap.gmail.com"
    aid=api("accounts",dict(name="Fake",username="test",password="demo",host="imap.example.test",enabled=False))["id"]
    api(f"accounts/{aid}/automation",dict(sync_minutes=45,sync_days=7,retention_days=120,retention_mode="trash",retention_scope="all",auto_filters=True))
    for name in ("first","second"):
        fid=api("filters",dict(name=name,criteria=dict(adv=[dict(field="subject",value="Test")])))["id"]
        api(f"filters/{fid}/actions",dict(type="export",params=dict(format="mbox.gz")))
    data=io.BytesIO()
    raw=b"From: a@example.test\r\nSubject: Test %d\r\n\r\nExample\r\n"
    with zipfile.ZipFile(data,"w") as z:
        z.writestr("Inbox/cur/one:2,SF",raw%1)
        z.writestr("Inbox/new/two",raw%2)
        z.writestr("Inbox/cur/three:2,T",raw%3)
        z.writestr("Inbox/tmp/partial",raw%4)
        z.writestr("Clients.sbd/Child.msf",b"index")
        z.writestr("Clients.sbd/Child",b"From a@test Fri Jan 01 00:00:00 2021\n"+raw%5+b"\r\n")
    j=upload("mail.zip",data.getvalue())
    done(j,"waiting")
    assert api("search",{})["total"]==3
    assert not api("exports")
    user=s
    snapshot=done(api("export",dict(format="backup",pending=True))["job_id"])["result"]["file"]
    blob=s.get(base+"/api/exports/"+snapshot).content
    s=fresh()
    done(upload("pending.tar.gz",blob))
    waiting=[job for job in api("jobs") if job["status"]=="waiting"]
    assert len(waiting)==1 and waiting[0]["result"]["new"]==3,waiting
    s=user
    print("Pending native batch OK")
    url=f"jobs/{j}/filters/"
    deadline = time.monotonic() + 90
    while True:
        response = s.post(base + "/api/" + url + "preview", json={})
        if response.status_code != 409 or response.json().get("detail") not in (
            "Address indexing in progress", "Indicizzazione indirizzi in corso"
        ):
            response.raise_for_status()
            preview = response.json()
            break
        assert time.monotonic() < deadline, "Address indexing timeout"
        time.sleep(1)
    assert [i["count"] for i in preview["items"]]==[3,0],preview
    assert s.post(base+"/api/"+url+"apply",json=dict(token="stale")).status_code==409
    api(url+"apply",dict(token=preview["token"]))
    assert s.post(base+"/api/"+url+"apply",json=dict(token=preview["token"])).status_code==409
    assert done(j)["result"]["filters"][0]["name"]=="first"
    assert not any(row["type"]=="filter_run" for row in api("jobs"))
    file=next(f["name"] for f in api("exports") if f["name"].endswith(".mbox.gz"))
    assert gzip.decompress(s.get(base+"/api/exports/"+file).content).count(b"Subject: Test")==3
    print("batch, preview, dedup and maildir OK",flush=True)
    for fmt in ("mbox","mbox.gz","eml-folders","mbox-folders","tgz","backup"):
        secret=secrets.token_urlsafe(20)
        jid=api("export",dict(format=fmt,include_credentials=True,password=secret))["job_id"]
        job=done(jid)
        fn=job["result"]["file"]
        blob=s.get(base+"/api/exports/"+fn).content
        if fmt.endswith("-folders"):
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                assert sum(z.read(n).count(b"Subject: Test") for n in z.namelist())==3
        if fmt=="backup":
            with tarfile.open(fileobj=io.BytesIO(blob)) as t:
                assert "vault.bin" in t.getnames()
                assert any(f.startswith("history/") for f in t.getnames())
            snapshot=api("filters")["filters"]
            s=fresh()
            done(upload("restore.tar.gz",blob,secret,True))
            restored_filters=api("filters")["filters"]
            for field in ("name","enabled","created_at","last_matched_at","matched_total"):
                assert [x[field] for x in restored_filters]==[x[field] for x in snapshot],field
            assert any(row["type"]=="import_path" and row["status"]=="done" for row in api("jobs"))
            print("Native job history, filter state and statistics OK")
            restored=api("accounts")[0]
            assert restored["has_password"] and not restored["enabled"]
            assert restored["sync_minutes"]==45 and restored["sync_days"]==7 and restored["retention_days"]==120
            assert restored["auto_filters"] and restored["retention_scope"]=="all"
            assert api("search",{})["total"]==3
        print(fmt,"OK",flush=True)
    s=fresh()
    fid=api("filters",dict(name="pause",criteria=dict(adv=[dict(field="subject",value="Test")])))["id"]
    api(f"filters/{fid}/actions",dict(type="export",params=dict(format="mbox.gz")))
    j=upload("pause.mbox",b"".join(b"From a@test Fri Jan 01 00:00:00 2021\n"+raw%i+b"\r\n" for i in range(1200)))
    done(j,"running")
    api(f"jobs/{j}/pause",dict(pause=True))
    done(j,"paused")
    api(f"jobs/{j}/pause",dict(pause=False))
    done(j,"waiting")
    api(f"jobs/{j}/filters/skip",{})
    done(j)
    assert api("search",{})["total"]==1200
    print("pause/resume/skip OK")
    s=fresh()
    api("protection",dict(defaults,backup=1,verify=1))
    for _ in range(90):
        rows=api("jobs")
        assert not any(j["status"]=="error" for j in rows),rows
        if {"export","integrity"}<={j["type"] for j in rows if j["status"]=="done"}:
            break
        time.sleep(1)
    else:
        raise AssertionError(rows)
    assert any(j["result"]["file"].startswith("mailarchive-auto-") for j in rows if j["type"]=="export")
    print("Scheduled backup and verification OK")
finally:
    for uid in users:
        admin.post(base+"/manage/users",json=dict(id=uid,enabled=False)).raise_for_status()
