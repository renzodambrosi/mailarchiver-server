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
    done(upload("mail.eml",raw,gmail_account_id=aid,takeout_complete=True))
    assert api("accounts")[0]["takeout_cursor_at"].startswith("2025-12-08")
    print("Gmail checkpoint Server OK")
    api(f"accounts/{aid}/automation",dict(sync_minutes=40,sync_days=7,retention_days=40,retention_mode="trash"))
    for _ in range(50):
        if api("search",dict(q="Watermelon"))["total"]:break
        time.sleep(1)
    smart=dict(name="Reports",criteria=dict(same_attachment=True,adv=[
        dict(field="extension",value="txt"),dict(field="part_min",value="1")]))
    api("smart",smart)
    job=done(api("export",{"format":"sqlite"})["job_id"])
    file=s.get(base+"/api/exports/"+job["result"]["file"]).content
    secret=os.urandom(32)
    encoded=base64.b64encode(secret).decode()
    with tempfile.TemporaryDirectory() as tmp:
        plain=Path(tmp)/"plain.sqlite"
        plain.write_bytes(file)
        with sqlite3.connect(plain) as conn:
            assert conn.execute("SELECT count(*) FROM jobs WHERE status='done'").fetchone()[0]
            assert conn.execute("SELECT secret_enc FROM accounts").fetchone()[0] is None
            assert conn.execute("SELECT count(*) FROM blobs").fetchone()[0]==1
            assert conn.execute("SELECT count(*) FROM email_blobs").fetchone()[0]==1
    job=done(api("export",dict(format="sqlite",include_credentials=True,light_key=encoded))["job_id"])
    assert encoded not in str(job)
    file=s.get(base+"/api/exports/"+job["result"]["file"]).content
    assert secret not in file
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        exe=root/"MailArchiver"
        shutil.copy(sys.argv[1],exe)
        (root/"dati").mkdir()
        db=root/"dati/archivio.sqlite"
        db.write_bytes(file)
        keyfile=root/"dati/credentials.key"
        keyfile.write_bytes(secret)
        keyfile.chmod(0o600)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        (root/"MailArchiver.ini").write_text(f"[generale]\nporta={port}\n")
        p=subprocess.Popen([exe,"--no-browser"],cwd=tmp,stdout=subprocess.DEVNULL)
        try:
            url=f"http://127.0.0.1:{port}/api/"
            for _ in range(40):
                time.sleep(.25)
                assert p.poll() is None
                try:
                    if requests.get(url+"config",timeout=2).ok:break
                except requests.ConnectionError:pass
            for term in ("Sunflower","Watermelon","Example"):
                r=requests.post(url+"search",json=dict(q=term))
                assert r.ok and r.json()["total"]==1,(term,r.text[:120])
            eid=r.json()["items"][0]["id"]
            assert requests.get(url+f"emails/{eid}/eml").content==raw
            assert requests.get(url+"smart").json()==[smart]
            acc=requests.get(url+"accounts").json()[0]
            assert not acc["enabled"] and acc["has_password"] and acc["sync_range"]=="7d"
            assert acc["takeout_cursor_at"].startswith("2025-12-08"),acc.keys()
            (root/"importa").mkdir(exist_ok=True)
            (root/"importa"/"copy.eml").write_bytes(raw)
            fields=dict(root="i",path="copy.eml",gmail_account_id=acc["id"])
            assert requests.post(url+"import/path",json=fields).status_code==400
            for date,expected in [("2025-12-09T12:00:00Z","2025-12-09"),("","2025-12-08")]:
                fields.update(takeout_complete=True,takeout_date=date)
                resp=requests.post(url+"import/path",json=fields)
                assert resp.ok,resp.text[:180]
                for _ in range(60):
                    row=requests.get(url+"jobs/"+str(resp.json()["job_id"])).json()
                    if row["status"]=="done":break
                    assert row["status"]!="error",row["message"]
                    time.sleep(.25)
                assert requests.get(url+"accounts").json()[0]["takeout_cursor_at"].startswith(expected),row["message"]
            print("Light: EML identical, subject, body, attachment and disabled account OK",flush=True)
        finally:
            p.terminate()
            p.wait(timeout=10)
    s=fresh()
    # Enrich a snapshot using the previous Light schema and a self-signed test credential.
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        db=root/"archive.sqlite"
        db.write_bytes(file)
        subprocess.run(["openssl","req","-newkey","rsa:2048","-nodes","-x509","-subj","/CN=test.invalid","-days","1","-keyout",str(root/"key"),"-out",str(root/"crt")],check=True,stderr=subprocess.DEVNULL)
        cert=subprocess.check_output(["openssl","pkcs12","-export","-in",str(root/"crt"),"-inkey",str(root/"key"),"-passout","pass:"])
        with sqlite3.connect(db) as c:
            c.execute("INSERT INTO accounts(name,host,username,auth_type,cert_path,enabled,created_at) VALUES('ZZclient','test.invalid','user','external','C:\\test\\mail.p12',0,1234567890)")
            c.execute("INSERT INTO imap_folders VALUES('TEST/deposit')")
            c.execute("INSERT INTO stripped_messages SELECT min(id),? FROM emails",("a"*64,))
            c.execute("INSERT INTO jobs(type,status,message,created_at) VALUES('import_path','done','history-marker',1234567890)")
            c.execute("INSERT INTO jobs(type,status,message,created_at) VALUES('import_path','running','never-run',1234567890)")
            c.execute("INSERT INTO filters(name,matched_total,last_matched_at,created_at) VALUES('stats',9,1600000000,1500000000)")
        file=db.read_bytes()
    meta=api("uploads",dict(name="light.sqlite",size=len(file),stamp=time.time(),sample="light"))
    key="uploads/"+meta["id"]
    s.put(base+"/api/"+key+"?offset=0",data=file).raise_for_status()
    path=api(key+"/finish",{})["path"]
    for _ in range(2):
        done(api("light",dict(path=path,key=encoded,certs={"mail.p12":base64.b64encode(cert).decode()}))["job_id"])
    assert api("accounts")[0]["takeout_cursor_at"].startswith("2025-12-08")
    assert smart in api("smart")
    assert api("accounts")[0]["has_password"]
    assert api("accounts")[0]["sync_minutes"]==40
    assert api("search",dict(q="Watermelon"))["total"]==1
    job=done(api("export",dict(format="sqlite",include_credentials=True,light_key=encoded))["job_id"])
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        db=root/"archive.sqlite"
        db.write_bytes(s.get(base+"/api/exports/"+job["result"]["file"]).content)
        with sqlite3.connect(db) as c:
            import json
            assert json.loads(c.execute("SELECT criteria FROM smart_folders WHERE name='Reports'").fetchone()[0])==smart["criteria"]
            assert c.execute("SELECT count(*) FROM stripped_messages WHERE original_sha=?",("a"*64,)).fetchone()[0]==1
            assert c.execute("SELECT count(*) FROM jobs WHERE message='history-marker'").fetchone()[0]==1
            assert not c.execute("SELECT 1 FROM jobs WHERE message='never-run'").fetchone()
            assert c.execute("SELECT 1 FROM imap_folders WHERE name='TEST/deposit'").fetchone()
            assert c.execute("SELECT matched_total,last_matched_at,created_at FROM filters WHERE name='stats'").fetchone()==(9,1600000000,1500000000)
            assert cert not in db.read_bytes()
        (root/"credentials.key").write_bytes(secret)
        subprocess.run([sys.executable,"tools/light_certificates.py",str(db),str(root/"credentials.key")],check=True)
        assert next(root.glob('client-*.p12')).read_bytes()==cert
    print("History, filters, IMAP folders and PKCS#12 OK")
    print("Light to PostgreSQL OK")
    integrity=done(api("integrity",{})["job_id"])["result"]
    assert integrity["errors"]==0 and integrity["checked"]>=1
    password=secrets.token_urlsafe(24)
    opts=dict(format="sqlite",include_credentials=True,password=password)
    job=done(api("export",opts)["job_id"])
    file=s.get(base+"/api/exports/"+job["result"]["file"]).content
    assert password.encode() not in file
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        exe=root/"MailArchiver"
        shutil.copy(sys.argv[1],exe)
        (root/"dati").mkdir()
        db=root/"dati/archivio.sqlite"
        db.write_bytes(file)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        (root/"MailArchiver.ini").write_text(f"[generale]\nporta={port}\n")
        p=subprocess.Popen([exe,"--no-browser"],cwd=tmp,stdout=subprocess.DEVNULL)
        try:
            url=f"http://127.0.0.1:{port}/api/"
            for _ in range(40):
                time.sleep(.25)
                assert p.poll() is None
                try:
                    if requests.get(url+"config",timeout=2).ok:break
                except requests.ConnectionError:pass
            assert not requests.post(url+"vault/unlock",json=dict(password="wrong")).ok
            requests.post(url+"vault/unlock",json=dict(password=password)).raise_for_status()
            def run_job(route,options):
                r=requests.post(url+route,json=options)
                r.raise_for_status()
                for _ in range(100):
                    row=requests.get(url+"jobs/"+str(r.json()["job_id"])).json()
                    if row["status"]=="done":return row["result"]
                    assert row["status"]!="error",row["message"]
                    time.sleep(.25)
                raise AssertionError("timeout")
            assert run_job("integrity",{})["errors"]==0
            name=run_job("export",opts)["file"]
            file=(root/"esportazioni"/name).read_bytes()
            assert password.encode() not in file
        finally:
            p.terminate()
            p.wait(timeout=10)
    s=fresh()
    meta=api("uploads",dict(name="light.sqlite",size=len(file),stamp=time.time(),sample="light"))
    key="uploads/"+meta["id"]
    s.put(base+"/api/"+key+"?offset=0",data=file).raise_for_status()
    path=api(key+"/finish",{})["path"]
    done(api("light",dict(path=path,portable_password=password))["job_id"])
    assert api("accounts")[0]["has_password"]
    assert api("search",dict(q="Watermelon"))["total"]==1
    print("Portable credentials and integrity Server -> Light -> Server OK")
finally:
    for uid in users:
        admin.post(base+"/manage/users",json=dict(id=uid,enabled=False)).raise_for_status()
