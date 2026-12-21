"""This router is only reachable on a tenant's private Unix socket."""
import os
import secrets
from datetime import datetime
from fastapi import APIRouter,HTTPException,Request
from starlette.concurrency import run_in_threadpool
from . import db
from .store import store_message

router=APIRouter()

def _db_folders() -> list[str]:
    with db.conn() as c:
        return [r["name"] for r in c.execute("SELECT name FROM imap_folders ORDER BY name").fetchall()]


def _db_create(name: str) -> bool:
    with db.conn() as c:
        n = c.execute("INSERT INTO imap_folders(name) VALUES (%s) ON CONFLICT DO NOTHING", (name,)).rowcount
        c.commit()
        return n > 0


def _db_delete(name: str):
    with db.conn() as c:
        c.execute("DELETE FROM imap_folders WHERE name=%s OR starts_with(name,%s)", (name, name + "/"))
        c.commit()


def _db_rename(old: str, new: str):
    with db.conn() as c:
        c.execute("UPDATE imap_folders SET name = %s || substr(name, %s) WHERE name=%s OR starts_with(name,%s)",
                  (new, len(old) + 1, old, old + "/"))
        c.commit()


def _db_uidnext() -> int:
    with db.conn() as c:
        r = c.execute("SELECT coalesce(max(id),0)+1 AS n FROM email_locations").fetchone()
        return r["n"]


def _db_append(mailbox: str, data: bytes, seen: bool, flagged: bool, internal_date) -> int:
    from .capacity import check
    check(len(data),fresh=True)
    with db.conn() as c:
        with c.cursor() as cur:
            loc = {"vfolder": f"IMAP/{mailbox}", "source_type": "imap-in", "source_path": "client IMAP",
                   "internal_date": internal_date}
            eid, new = store_message(cur, data, [loc], internal_date=internal_date,
                                   flags={"seen": seen, "flagged": flagged},by_hash=True)
            if new and cur.execute("SELECT id FROM filters WHERE enabled AND actions <> '[]' LIMIT 1").fetchone():
                job=cur.execute("""INSERT INTO jobs(type,status,params,message) VALUES ('deposit','waiting','{}','IMAP APPEND') RETURNING id""").fetchone()
                cur.execute("UPDATE emails SET intake=%s WHERE id=%s",(job["id"],eid))
                from .batches import deposit_auto
                if deposit_auto(cur):
                    cur.execute("""INSERT INTO batch_work(job_id,snapshot)
                        SELECT %s,jsonb_agg(r ORDER BY position,id) FROM
                        (SELECT id,position,name,criteria,actions FROM filters WHERE enabled) r""",(job["id"],))
                    cur.execute("UPDATE jobs SET status='filter_pending' WHERE id=%s",(job["id"],))
            elif new:
                cur.execute("UPDATE emails SET filters_applied=true WHERE id=%s",(eid,))
            r = cur.execute("SELECT max(id) AS id FROM email_locations WHERE email_id=%s AND source_type='imap-in'",
                            (eid,)).fetchone()
        c.commit()
        return r["id"] or 1




@router.post("/private/deposit/{op}")
async def handle(req:Request,op:str):
    if not secrets.compare_digest(req.headers.get("x-internal",""),os.environ["DEPOSIT_KEY"]):
        raise HTTPException(403)
    if op=="append":
        q=req.query_params
        stamp=datetime.fromisoformat(q["date"]) if q.get("date") else None
        return await run_in_threadpool(_db_append,q["folder"],await req.body(),q["seen"]=="1",q["flag"]=="1",stamp)
    functions={"folders":_db_folders,"create":_db_create,"delete":_db_delete,"rename":_db_rename,"uidnext":_db_uidnext}
    return await run_in_threadpool(functions[op],*await req.json())
