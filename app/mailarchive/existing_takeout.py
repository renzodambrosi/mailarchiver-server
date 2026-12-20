"""Associate an archived Takeout without reading the export or connecting to IMAP."""
import hashlib
import re
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from . import db, takeout
from .archive import norm_folder

router = APIRouter()
IDENTITY = """SELECT username,host,port,takeout_at::text,sync_cursor::text,last_sync_at::text
              FROM accounts WHERE id=%s AND provider='gmail' FOR UPDATE"""
SOURCE = """ FROM emails e WHERE e.purged_at IS NULL
    AND EXISTS (SELECT 1 FROM email_locations l WHERE l.email_id=e.id AND NOT l.hidden
                AND (l.vfolder=%(folder)s OR starts_with(l.vfolder,%(folder)s || '/')))
    AND EXISTS (SELECT 1 FROM email_locations f WHERE f.email_id=e.id AND f.source_type IN ('file','takeout'))"""


class Link(BaseModel):
    username: str
    folder: str
    preview: int | None = None
    confirm: bool = False
    since: str = ""


@router.post("/api/accounts/{aid}/takeout")
def enqueue(aid: int, req: Link):
    try:
        folder = norm_folder(req.folder)
        since = takeout.start(req.since)
    except ValueError:
        raise HTTPException(400, "Gmail / Takeout")
    with db.conn() as c:
        account = c.execute(IDENTITY, (aid,)).fetchone()
        if not account or account["username"] != req.username or not folder:
            raise HTTPException(400, "Gmail / Takeout")
        if c.execute("""SELECT 1 FROM jobs WHERE status IN ('queued','running','paused') AND
            ((type='imap_sync' AND params->>'account_id'=%s) OR params->>'gmail_account_id'=%s)""",
            (str(aid), str(aid))).fetchone():
            raise HTTPException(409, "Sincronizzazione già in corso per questo account")
        params = dict(gmail_account_id=aid, identity=account, folder=folder)
        if req.preview is not None:
            row = c.execute("""SELECT params,result FROM jobs WHERE id=%s AND type='takeout_link'
                AND status='done' AND created_at>=now()-interval '1 hour'""", (req.preview,)).fetchone()
            if not req.confirm or not row or row["params"] != params or not row["result"]["count"]:
                raise HTTPException(409, "Takeout: repeat preview")
            params.update(expected=row["result"], since=since)
        job = c.execute("INSERT INTO jobs(type,params) VALUES ('takeout_link',%s) RETURNING id",
                        (Jsonb(params),)).fetchone()
        return {"job_id": job["id"]}


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat() if stamp > 0 else ""


def run(ctx):
    p = ctx.params
    aid = p["gmail_account_id"]
    digest = hashlib.sha256()
    scanned = dated = latest = 0
    selected = []
    with db.conn() as c:
        total = c.execute("SELECT count(*) n" + SOURCE, p).fetchone()["n"]
        ctx.update(0, total, p["folder"], force=True)
        with c.cursor(name="takeout_headers") as cur:
            cur.itersize = 256
            cur.execute("""SELECT e.id,e.raw_sha256,(SELECT substring(m.header_raw FROM 1 FOR 65536)
                FROM mime_parts m WHERE m.email_id=e.id AND m.parent_path IS NULL LIMIT 1) AS header"""
                + SOURCE + " ORDER BY e.id", p)
            for row in cur:
                scanned += 1
                if scanned % 256 == 0:
                    ctx.update(progress=scanned)
                head = row["header"] or b""
                if not re.search(rb"(?im)^x-gmail-labels:", head):
                    continue
                selected.append(row["id"])
                digest.update(f"{row['id']}:{row['raw_sha256']}\n".encode())
                stamp = takeout.received(head)
                if stamp:
                    dated += 1
                    latest = max(latest, stamp)
        ctx.update(progress=scanned, force=True)
        result = dict(count=len(selected), scanned=scanned, dated=dated, latest=iso(latest),
                      since=iso(latest-172800), digest=digest.hexdigest())
        if "expected" not in p:
            return result, f"Takeout: {len(selected)} / {scanned}"
        since = p["since"] or latest-172800
        if since <= 0 or not selected or result != p["expected"]:
            raise ValueError("Takeout: repeat preview")
        if c.execute(IDENTITY, (aid,)).fetchone() != p["identity"]:
            raise ValueError("Gmail account changed")
        c.execute("CREATE TEMP TABLE selected_takeout (id bigint PRIMARY KEY) ON COMMIT DROP")
        with c.cursor() as cur, cur.copy("COPY selected_takeout FROM STDIN") as copy:
            for mid in selected:
                copy.write_row((mid,))
        c.execute("ANALYZE selected_takeout")
        c.execute("SELECT pg_advisory_xact_lock(749211)")
        valid = c.execute("SELECT count(*) n"+SOURCE+" AND e.id IN (SELECT id FROM selected_takeout)", p).fetchone()
        if valid["n"] != len(selected) or c.execute("""SELECT 1 FROM email_locations l
            JOIN selected_takeout t ON t.id=l.email_id
            WHERE l.source_type='takeout' AND l.account_id<>%s LIMIT 1""", (aid,)).fetchone():
            raise ValueError("Takeout: folder changed or linked to another account")
        c.execute("""INSERT INTO email_locations(email_id,vfolder,source_type,account_id,hidden)
            SELECT t.id,%s,'takeout',%s,true FROM selected_takeout t WHERE NOT EXISTS
            (SELECT 1 FROM email_locations l WHERE l.email_id=t.id AND l.account_id=%s AND l.source_type='takeout')""",
            (p["folder"], aid, aid))
        ctx.check_cancel()
        c.execute("UPDATE accounts SET takeout_at=to_timestamp(%s),sync_cursor=to_timestamp(%s) WHERE id=%s",
                  (since,since,aid))
        result["applied"] = iso(since)
        return result, f"Gmail · {len(selected)} → {iso(since)}"
