"""Coda lavori su Postgres (FOR UPDATE SKIP LOCKED)."""
from __future__ import annotations

import time

from psycopg.types.json import Jsonb

from . import db


class Cancelled(Exception):
    pass


def enqueue(type_: str, params: dict | None = None) -> int:
    with db.conn() as c:
        row = c.execute(
            "INSERT INTO jobs(type, params) VALUES (%s, %s) RETURNING id", (type_, Jsonb(params or {}))
        ).fetchone()
        c.commit()
        return row["id"]


def claim():
    with db.conn() as c:
        row = c.execute(
            """UPDATE jobs SET status='running', started_at=now()
               WHERE id = (SELECT id FROM jobs WHERE status='queued' ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
               RETURNING *"""
        ).fetchone()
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
        self.progress = 0
        self.total = None
        self.message = ""

    def log(self, line: str):
        self._logbuf.append(time.strftime("%Y-%m-%d %H:%M:%S ") + line)
        self.flush(force=len(self._logbuf) > 50)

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
        self._last = now
        logtxt = "\n".join(self._logbuf) + ("\n" if self._logbuf else "")
        self._logbuf = []
        with db.conn() as c:
            row = c.execute(
                """UPDATE jobs SET progress=%s, total=%s, message=%s, log = right(log || %s, 200000)
                   WHERE id=%s RETURNING cancel_requested""",
                (self.progress, self.total, self.message[:1000], logtxt, self.id),
            ).fetchone()
            c.commit()
        if row and row["cancel_requested"]:
            raise Cancelled()

    def check_cancel(self):
        self.flush()


def finish(job_id: int, status: str, message: str = "", result=None, log_tail: str = ""):
    with db.conn() as c:
        c.execute(
            """UPDATE jobs SET status=%s, message=%s, result=%s, finished_at=now(),
                 log = right(log || %s, 200000) WHERE id=%s""",
            (status, message[:2000], Jsonb(result) if result is not None else None, log_tail, job_id),
        )
        c.commit()
