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
        self.cache=False
        saved=ctx.job.get("resume_state") or {}
        if not saved and ctx.params.get("light_resume"):
            saved=self.verify_light(ctx,ctx.params["light_resume"])
        if saved and saved["signature"]!=self.signature:
            raise ValueError("Import source changed")
        self.offset=saved.get("offset",0)
        self.skip=0 if self.offset else saved.get("count",0)
        self.count=saved.get("count",0)
        self.chain=saved.get("chain","") if self.offset else ""
        self.digest=hashlib.sha256()
        self.expected=saved.get("digest")
        for field in ("new","dup","errors","latest"):
            if field in saved:
                setattr(imp,field,saved[field])
        if self.offset:
            imp.deleted=saved["deleted"]
        if saved:
            ctx.log(f"Resume · {self.count} · offset {self.offset}")

    def verify_light(self,ctx,point):
        from .importers.files import iter_mbox
        from types import SimpleNamespace
        file=Path(self.path)
        size=int(str(point["stamp"]).split(":")[0])
        if not file.is_file() or file.stat().st_size!=size or not 0<point["offset"]<=size:
            raise ValueError("Import source changed")
        chain=""
        position=SimpleNamespace(offset=0)
        with file.open("rb") as stream:
            for n,raw in enumerate(iter_mbox(stream,position),1):
                ctx.check_cancel()
                chain=hashlib.sha256((chain+hashlib.sha256(raw).hexdigest()).encode()).hexdigest()
                if position.offset==point["offset"] and n==point["count"] and chain==point["chain"]:
                    return dict(signature=self.signature,count=n,offset=position.offset,deleted=0,chain=chain)
                if position.offset>=point["offset"]:
                    break
        raise ValueError("Import prefix changed")

    def process(self,raw):
        message=hashlib.sha256(raw)
        self.chain=hashlib.sha256((self.chain+message.hexdigest()).encode()).hexdigest()
        self.digest.update(message.digest())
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
        data=dict(cache=self.cache,signature=self.signature,count=self.count,digest=self.digest.hexdigest(),offset=self.offset,
                  new=imp.new,dup=imp.dup,errors=imp.errors,deleted=imp.deleted,latest=imp.latest)
        if self.offset:
            data.update(chain=self.chain,stamp=str(Path(self.path).stat().st_size)+":server")
        imp.conn.execute("UPDATE jobs SET resume_state=%s WHERE id=%s",(Jsonb(data),self.id))


def restart(c):
    # A remote action might have succeeded before interruption. Never repeat it.
    c.execute("""UPDATE jobs SET status='waiting',pause_requested=false,message='STOP · Review interrupted filters'
        WHERE status IN ('running','paused') AND NOT cancel_requested
        AND EXISTS(SELECT 1 FROM batch_work b WHERE b.job_id=jobs.id)""")
    c.execute("DELETE FROM batch_work WHERE job_id IN (SELECT id FROM jobs WHERE status='waiting')")
    c.execute("""UPDATE jobs SET status='queued',pause_requested=false,
        params=params||'{"recovered":true,"auto_filters":false,"retention":null}'::jsonb
        WHERE status IN ('running','paused') AND NOT cancel_requested
        AND type IN ('import_path','imap_sync','integrity')
        AND NOT EXISTS (SELECT 1 FROM batch_work b WHERE b.job_id=jobs.id)""")
