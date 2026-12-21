"""Per-tenant admission limits. Always allow deletion and recovery operations."""
import os
from pathlib import Path
import stat
import time
from threading import Lock


def files_size(path):
    total=0
    for root,dirs,files in os.walk(path,followlinks=False):
        for name in files:
            try:
                entry=os.stat(os.path.join(root,name),follow_symlinks=False)
                if stat.S_ISREG(entry.st_mode):
                    total+=entry.st_size
            except FileNotFoundError:
                pass
    return total


lock=Lock()
expires=0
used=0


def check(extra=0,conn=None,fresh=False):
    global expires,used
    marker=os.getenv("QUOTA_FILE")
    if not marker:
        return
    limit=int(Path(marker).read_text())*1048576
    if not limit:
        return
    from . import db
    from contextlib import nullcontext
    if fresh or time.monotonic()>=expires:
        with (nullcontext(conn) if conn is not None else db.conn()) as c:
            with lock:
                if fresh or time.monotonic()>=expires:
                    size=c.execute("SELECT pg_database_size(current_database()) AS n").fetchone()["n"]
                    used=size+files_size(os.environ["TENANT_HOME"])
                    expires=time.monotonic()+3
    if used+extra>=limit:
        raise OSError("Quota disco superata / Disk quota exceeded")


def job(kind):
    if kind in ("import_path","import_archive","light","imap_sync","export","export_selection","reindex"):
        check()
