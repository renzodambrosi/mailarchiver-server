"""Remove one unchanged file relative to the signed-in user's import directory."""
from contextlib import ExitStack
from hashlib import sha256
import os
import stat

from fastapi import HTTPException
from pydantic import BaseModel

from . import db


class RemoveFile(BaseModel):
    root: str
    path: str
    token: str


def fingerprint(st):
    if stat.S_ISREG(st.st_mode):
        return sha256(f"{st.st_dev}:{st.st_ino}:{st.st_size}:{st.st_ctime_ns}".encode()).hexdigest()


def remove(req):
    home=os.environ.get("TENANT_HOME")
    parts=req.path.split("/")
    if not home or req.root!="1" or any(p in ("",".","..") or "\x00" in p for p in parts):
        raise HTTPException(400,"percorso non valido")
    base=os.path.join(home,"import")
    target=os.path.join(base,*parts)
    with db.conn() as c, ExitStack() as stack:
        c.execute("SELECT pg_advisory_xact_lock(749210)")
        active=c.execute("""SELECT params->>'path' AS source FROM jobs
            WHERE type IN ('import_path','light','import_archive')
            AND status IN ('queued','running','paused')""")
        for job in active:
            source=job["source"]
            if source and (target==source or target.startswith(source.rstrip("/")+"/")
                           or target==source+".msf" or source==target+".msf"):
                raise HTTPException(409,"File in uso da una importazione")
        try:
            fd=None
            for folder in [base,*parts[:-1]]:
                fd=os.open(folder,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
                stack.callback(os.close,fd)
            st=os.stat(parts[-1],dir_fd=fd,follow_symlinks=False)
            if fingerprint(st)!=req.token:
                raise HTTPException(409,"File cambiato. Aggiorna la cartella")
            os.unlink(parts[-1],dir_fd=fd)
        except OSError:
            raise HTTPException(404,"File non disponibile") from None
    return {"deleted":True}
