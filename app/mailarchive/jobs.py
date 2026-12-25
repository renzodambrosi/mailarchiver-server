"""Coda lavori su Postgres (FOR UPDATE SKIP LOCKED)."""
from __future__ import annotations

import time

from psycopg.types.json import Jsonb

from . import db


class Cancelled(Exception):
    pass


def enqueue(type_: str, params: dict | None = None) -> int:
    with db.conn() as c:
        if type_ in ("import_path","import_archive","light"):
            import os
            c.execute("SELECT pg_advisory_xact_lock(749210)")
            aid=params.get("gmail_account_id")
            if aid:
                from fastapi import HTTPException
                a=c.execute("SELECT host,username FROM accounts WHERE id=%s AND provider='gmail' FOR UPDATE",(aid,)).fetchone()
                if not a:
                    raise HTTPException(400,"Parametri non validi")
                if c.execute("""SELECT 1 FROM jobs WHERE status IN ('queued','running','paused') AND
                    ((type IN ('import_path','takeout_link') AND params->>'gmail_account_id'=%s) OR
                     (type='imap_sync' AND params->>'account_id'=%s))""",(str(aid),str(aid))).fetchone():
                    raise HTTPException(409,"Sincronizzazione già in corso per questo account")
                params["gmail_identity"]=dict(a)
            if not os.path.exists(params["path"]):
                raise ValueError("File non disponibile")
        row = c.execute(
            "INSERT INTO jobs(type, params) VALUES (%s, %s) RETURNING id", (type_, Jsonb(params or {}))
        ).fetchone()
        c.commit()
        return row["id"]


def claim():
    with db.conn() as c:
        row = c.execute(
            """UPDATE jobs SET status='running', started_at=coalesce(started_at,now())
               WHERE id = (SELECT id FROM jobs WHERE status='queued' ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
               RETURNING *"""
        ).fetchone()
        if row:
            row["batch"]=bool(c.execute("SELECT 1 FROM batch_work WHERE job_id=%s AND planned IS NOT NULL",(row["id"],)).fetchone())
        c.commit()
        return row


class JobCtx:
    """Contesto passato ai gestori: progressi, log, cancellazione."""

    def __init__(self, job: dict):
        self.job = job
        self.id = job["id"]
        self.params = job["params"] or {}
        self._last = 0.0
        self._logbuf: list[str] = []
        self.started=time.monotonic()
        self.bytes=self.messages=0
        self.progress = 0
        self.total = None
        self.message = ""

    def log(self, line: str):
        self._logbuf.append(time.strftime("%Y-%m-%d %H:%M:%S ") + line)
        self.flush(force=len(self._logbuf) > 50)

    def note(self, line: str):
        """Queue a line for the next flush. Never raises, so it is safe while cancelling."""
        self._logbuf.append(time.strftime("%Y-%m-%d %H:%M:%S ") + line)

    def unsaved(self) -> str:
        """Lines not flushed yet, to append when the job ends early."""
        return "".join(line+"\n" for line in self._logbuf)

    def update(self, progress=None, total=None, message=None, force=False):
        if progress is not None:
            self.progress = progress
        if total is not None:
            self.total = total
        if message is not None:
            self.message = message
        self.flush(force)

    def flush(self, force=False):
        now = time.time()
        if not force and now - self._last < 1.5:
            return
        from . import protection
        protection.check()
        from .capacity import job as enforce_quota
        enforce_quota(self.job.get("type"))
        self._last = now
        logtxt = "\n".join(self._logbuf) + ("\n" if self._logbuf else "")
        self._logbuf = []
        elapsed=max(.1,time.monotonic()-self.started)
        size=self.progress if self.job["type"]=="import_path" else self.bytes
        rates=dict(zip_progress=getattr(self,"zip_progress",None),tar_entry=getattr(self,"tar_entry",None),mbps=round(size/elapsed/1e6,2),eps=round(self.messages/elapsed,2),
                   eta=max(0,round(elapsed*(self.total-self.progress)/self.progress)) if self.progress and self.total else None)
        with db.conn() as c:
            row = c.execute(
                """UPDATE jobs SET metrics=%s,progress=%s, total=%s, message=%s, log = right(log || %s, 200000)
                   WHERE id=%s RETURNING cancel_requested,pause_requested""",
                (Jsonb(rates),self.progress, self.total, self.message[:1000], logtxt, self.id),
            ).fetchone()
            c.commit()
        if row and row["pause_requested"] and not row["cancel_requested"]:
            mark=time.monotonic()
            while True:
                with db.conn() as c:
                    row=c.execute("""UPDATE jobs SET status=CASE WHEN pause_requested AND NOT cancel_requested THEN 'paused' ELSE 'running' END
                        WHERE id=%s RETURNING cancel_requested,pause_requested""",(self.id,)).fetchone()
                if not row or not row["pause_requested"] or row["cancel_requested"]:
                    break
                time.sleep(.8)
            self.started+=time.monotonic()-mark
            if row and not row["cancel_requested"] and getattr(self,"on_resume",None):
                self.on_resume()
        if row and row["cancel_requested"]:
            raise Cancelled()

    def check_cancel(self):
        self.flush()


def finish(job_id: int, status: str, message: str = "", result=None, log_tail: str = ""):
    with db.conn() as c:
        c.execute(
            """UPDATE jobs SET params=params-'ticket', status=%s, message=%s, result=%s, finished_at=now(),
                 log = right(log || %s, 200000) WHERE id=%s""",
            (status, message[:2000], Jsonb(result) if result is not None else None, log_tail, job_id),
        )
        c.execute("DELETE FROM batch_work WHERE job_id=%s",(job_id,))
        c.commit()


def enqueue_sync(c, params, *, cleanup=True):
    """Serialize checks and insertion on the same account, even across processes."""
    aid=params["account_id"]
    account=c.execute("SELECT * FROM accounts WHERE id=%s FOR UPDATE",(aid,)).fetchone()
    if not account:
        raise KeyError(f"account {aid} inesistente")
    existing=c.execute("""SELECT id FROM jobs WHERE (type='imap_sync' AND status IN ('queued','running','paused','filter_pending')
        AND params->>'account_id'=%s) OR (type IN ('import_path','takeout_link') AND status IN ('queued','running','paused') AND params->>'gmail_account_id'=%s) LIMIT 1""",(str(aid),str(aid))).fetchone()
    if existing:
        return None
    c.execute("UPDATE accounts SET last_check_at=now() WHERE id=%s",(aid,))
    params["retention"]=retention_snapshot(account) if cleanup else None
    return c.execute("INSERT INTO jobs(type,params) VALUES('imap_sync',%s) RETURNING id",
                     (Jsonb(params),)).fetchone()["id"]

def retention_snapshot(account):
    return {key:account[key] for key in ("host","port","username","enabled","retention_days","retention_scope","retention_mode")}


def clean_history(c, statuses, older_than_days=None) -> int:
    """Remove finished jobs from the list. Deleting an intake would SET NULL on every
    imported email, so linked jobs keep a stripped 'cleared' row outside history and exports."""
    age = "" if older_than_days is None else " AND finished_at < now() - make_interval(days => %s)"
    args = (list(statuses),) + (() if older_than_days is None else (older_than_days,))
    n = c.execute("""UPDATE jobs SET status='cleared', params='{}', metrics='{}',
                      log='', message=NULL, result=NULL, resume_state=NULL
                     WHERE status = ANY(%s)""" + age, args).rowcount
    c.execute("""DELETE FROM batch_work b USING jobs j
                 WHERE j.id=b.job_id AND j.status='cleared'""")
    c.execute("""DELETE FROM jobs j WHERE j.status='cleared'
                 AND j.light_history_key IS NULL
                 AND NOT EXISTS (SELECT 1 FROM emails e WHERE e.intake=j.id)""")
    return n


def history_days(c) -> int:
    """Days after which completed and cancelled jobs leave the list automatically (0 = never)."""
    row = c.execute("SELECT value FROM meta WHERE key='jobs_retention'").fetchone()
    try:
        return max(0, min(3650, int(row["value"]))) if row else 0
    except ValueError:
        return 0


def set_history_days(c, days: int):
    c.execute("""INSERT INTO meta(key,value) VALUES('jobs_retention',%s)
                 ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (str(days),))


def clean_old_history(c) -> int:
    days = history_days(c)
    return clean_history(c, ("done", "cancelled"), days) if days else 0
