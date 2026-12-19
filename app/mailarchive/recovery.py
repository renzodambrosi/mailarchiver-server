"""Durable import position. Compressed streams must replay their prefix."""
import hashlib
from pathlib import Path
from psycopg.types.json import Jsonb
from . import db


def fingerprint(root):
    root=Path(root)
    digest=hashlib.sha256()
    for path in ([root] if root.is_file() else sorted(root.rglob("*"))):
        if path.is_file() and not path.is_symlink():
            st=path.stat()
            digest.update(repr((str(path),st.st_size,st.st_mtime_ns)).encode())
    return digest.hexdigest()


class Position:
    def __init__(self,imp):
        ctx=imp.ctx
        self.id=ctx.id
        self.path=ctx.params["path"]
        self.signature=fingerprint(self.path)
        saved=ctx.job.get("resume_state") or {}
        if saved and saved["signature"]!=self.signature:
            raise ValueError("Import source changed")
        self.offset=saved.get("offset",0)
        self.skip=0 if self.offset else saved.get("count",0)
        self.count=saved.get("count",0)
        self.digest=hashlib.sha256()
        self.expected=saved.get("digest")
        for field in ("new","dup","errors","latest"):
            if field in saved:
                setattr(imp,field,saved[field])
        if self.offset:
            imp.deleted=saved["deleted"]
        if saved:
            ctx.log(f"Resume · {self.count} · offset {self.offset}")

    def process(self,raw):
        self.digest.update(hashlib.sha256(raw).digest())
        if self.skip:
            self.skip-=1
            if not self.skip and self.digest.hexdigest()!=self.expected:
                raise ValueError("Import prefix changed")
            return False
        self.count+=1
        return True

    def save(self,imp):
        if self.skip:
            return
        data=dict(signature=self.signature,count=self.count,digest=self.digest.hexdigest(),offset=self.offset,
                  new=imp.new,dup=imp.dup,errors=imp.errors,deleted=imp.deleted,latest=imp.latest)
        imp.conn.execute("UPDATE jobs SET resume_state=%s WHERE id=%s",(Jsonb(data),self.id))


def restart(c):
    c.execute("""UPDATE jobs SET status='queued',pause_requested=false,
        params=params||'{"recovered":true,"auto_filters":false,"retention":null}'::jsonb
        WHERE status IN ('running','paused') AND NOT cancel_requested
        AND type IN ('import_path','imap_sync','integrity')
        AND NOT EXISTS (SELECT 1 FROM batch_work b WHERE b.job_id=jobs.id)""")
