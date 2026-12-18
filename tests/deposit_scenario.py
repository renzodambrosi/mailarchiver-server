"""Integration check. Only run with a dedicated, new test database."""
import os
from urllib.parse import urlsplit
from psycopg.types.json import Jsonb
from mailarchive import db, addresses, batches, jobs, deposit_backend

if not urlsplit(os.environ["DATABASE_URL"]).path.startswith("/test_deposit_"):
    raise RuntimeError("Dedicated test database required")
db.init_schema()
with db.conn() as c:
    assert not c.execute("SELECT id FROM emails LIMIT 1").fetchone()
    c.execute("INSERT INTO filters(name,actions) VALUES('sample',%s)",
              (Jsonb([dict(type="assign",params=dict(folder="Checked"))]),))
for i,auto in enumerate([False,True,True]):
    batches.configure_deposit({"enabled":auto})
    raw=f"Subject: Inbox {i}\r\nFrom: a@example.test\r\nMessage-ID: <{i}@example.test>\r\n\r\nTest\r\n".encode()
    deposit_backend._db_append("INBOX",raw,False,False,None)
    with db.conn() as c:
        job=c.execute("SELECT id,status FROM jobs ORDER BY id DESC LIMIT 1").fetchone()
        assert job["status"]==("filter_pending" if auto else "waiting")
    addresses.batch()
    if i==0:
        batches.decide(job["id"],"skip")
    elif i==1:
        batches.decide(job["id"],"automatic")
        row=jobs.claim()
        assert row["batch"]
        result,msg=batches.run(jobs.JobCtx(row))
        jobs.finish(row["id"],"done",msg,result)
    else:
        batches.configure_deposit({"enabled":False})
        with db.conn() as c:
            assert c.execute("SELECT status FROM jobs WHERE id=%s",(job["id"],)).fetchone()["status"]=="waiting"
with db.conn() as c:
    assert c.execute("SELECT count(*) n FROM email_locations WHERE vfolder='Checked'").fetchone()["n"]==1
print("OK deposit manual, automatic and disabled while pending")
