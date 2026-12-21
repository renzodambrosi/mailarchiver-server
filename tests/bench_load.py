"""Load and measure a fresh test profile. Run from repository root."""
import tempfile,time,sys
from pathlib import Path
from load_profile import fresh,disable,base
from bench_queries import measure,actions

def generate(path,start,end):
    with open(path,'xb') as f:
        for i in range(start,end):
            subject='invoice' if i%10==0 else 'status'
            f.write((f'From test Sat Jan 01 00:00:00 2022\nDate: Sat, 1 Jan 2022 00:00:00 +0000\nFrom: a{i:07}@d{i%100}.test\nTo: b@test.local\nSubject: {subject}\nMessage-ID: <{i}@bench.test>\n\nreport token{i:07}\n\n').encode())

def api(path,body=None):
    r=s.request("GET" if body is None else "POST",base+"/api/"+path,json=body)
    assert r.ok,(path,r.status_code,r.text[:220])
    return r.json()


def submit(file):
    meta=api("uploads",dict(name=file.name,stamp=time.time(),size=file.stat().st_size,sample="bench"))
    key="uploads/"+meta["id"]
    with file.open("rb") as stream:
        while chunk:=stream.read(meta["chunk"]):
            s.put(base+"/api/"+key+"?offset="+str(stream.tell()-len(chunk)),data=chunk,timeout=120).raise_for_status()
    path=api(key+"/finish",{})["path"]
    return api("import/path",dict(root="1",path=path))["job_id"]

if __name__=="__main__":
    try:
        s=fresh()
        start=0
        with tempfile.TemporaryDirectory() as folder:
            for end in map(int,sys.argv[1:] or [100000,500000,1000000]):
                assert end>start
                path=Path(folder)/f"{end}.mbox"
                generate(path,start,end)
                jid=submit(path)
                t=time.monotonic()
                while True:
                    row=api(f"jobs/{jid}")
                    if row["status"]=="done":break
                    assert row["status"] in ("queued","running"),row["message"]
                    time.sleep(2)
                print(end,round(time.monotonic()-t,2),row["result"],flush=True)
                assert row["result"]["new"]==end-start and not row["result"]["errors"]
                start=end
                for _ in range(300):
                    if not api("addresses?role=sender")["pending"]:break
                    time.sleep(2)
                measure(api,end)
            actions(api)
    finally:
        disable()
