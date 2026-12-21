"""Per-profile maintenance. Only rotate backups registered after verification."""
import bz2
import gzip
import hashlib
import json
import lzma
import re
import shutil
import tarfile
import time
from contextlib import contextmanager, ExitStack
from pathlib import Path
from psycopg.types.json import Jsonb
from . import db
from .config import settings

DEFAULT=dict(reserve=256,keep=3,backup=0,verify=0,limit=100)


def options(c):
    row=c.execute("SELECT value FROM meta WHERE key='protection'").fetchone()
    return DEFAULT | (json.loads(row["value"]) if row else {})


def save(c,p):
    if set(p)!=set(DEFAULT) or any(type(v)!=int or not int(k in ("keep","limit"))<=v<=1000000 for k,v in p.items()):
        raise ValueError("Invalid protection settings")
    c.execute("""INSERT INTO meta(key,value) VALUES('protection',%s)
                 ON CONFLICT(key) DO UPDATE SET value=excluded.value""",(json.dumps(p),))


def low(p):
    # The database may be on a different filesystem. Only its free KiB are shared.
    metric=Path("/capacity/free")
    if p["reserve"] and metric.exists():
        if int(metric.read_text())<p["reserve"]*1024:
            return True
    for folder in (settings.data_dir,settings.work_dir,settings.export_dir):
        path=Path(folder)
        while not path.exists() and path.parent!=path:
            path=path.parent
        if shutil.disk_usage(path).free<p["reserve"]*1048576:
            return True
    return False


def check():
    with db.conn() as c:
        if low(options(c)):
            raise OSError("Spazio insufficiente / Insufficient disk space")


def schedule(c):
    p=options(c)
    for key,kind in (("backup","export"),("verify","integrity")):
        if not p[key]:
            continue
        if not c.execute("SELECT pg_try_advisory_xact_lock(749231) ok").fetchone()["ok"]:
            return
        mark="last_"+key
        row=c.execute("SELECT value FROM meta WHERE key=%s",(mark,)).fetchone()
        now=int(time.time())
        if row and now-int(row["value"])<p[key]*3600:
            continue
        if c.execute("SELECT 1 FROM jobs WHERE type IN ('export','integrity') AND status IN ('queued','running','paused')").fetchone():
            return
        c.execute("INSERT INTO jobs(type,params) VALUES(%s,%s)",(kind,Jsonb(dict(maintenance=True))))
        c.execute("INSERT INTO meta(key,value) VALUES(%s,%s) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(mark,str(now)))


def rotate(name):
    with db.conn() as c:
        c.execute("INSERT INTO auto_copies(name) VALUES(%s)",(name,))
        for row in c.execute("SELECT name FROM auto_copies ORDER BY name DESC OFFSET %s",(options(c)["keep"],)).fetchall():
            if re.fullmatch(r"mailarchive-auto-[0-9-]+\.tar\.gz",row["name"]):
                (Path(settings.export_dir)/row["name"]).unlink(missing_ok=True)
                c.execute("DELETE FROM auto_copies WHERE name=%s",(row["name"],))


@contextmanager
def archive_stream(source,ctx):
    # Let the codec read through its trailer instead of stopping at TAR EOF.
    head=source.read(6)
    source.seek(0)
    with ExitStack() as stack:
        data=source
        for magic,codec in ((b"\x1f\x8b",gzip.GzipFile),(b"BZh",bz2.BZ2File),(b"\xfd7zXZ",lzma.LZMAFile)):
            if head.startswith(magic):
                data=stack.enter_context(codec(fileobj=source) if codec is gzip.GzipFile else codec(source))
                break
        tar=stack.enter_context(tarfile.open(fileobj=data,mode="r|"))
        yield tar
        if tar.fileobj.tell()!=tar.offset+512 or tar.fileobj.read(512)!=bytes(512):
            raise ValueError("Invalid TAR trailer")
        while block:=tar.fileobj.read(1048576):
            if ctx:
                ctx.check_cancel()
            if block.strip(b"\0"):
                raise ValueError("Unexpected data after TAR")


def verify(path,ctx,total):
    count=0
    expected=summary=None
    with open(path,"rb") as source,archive_stream(source,ctx) as tar:
        for member in tar:
            ctx.check_cancel()
            name=member.name
            if name.startswith("emails/") and name.endswith(".json"):
                if expected:
                    raise ValueError("Missing EML")
                meta=json.load(tar.extractfile(member))
                if not name.endswith(".purged.json"):
                    expected=(name[:-5]+".eml",meta["sha256"])
                count+=1
            elif name.endswith(".eml"):
                digest=hashlib.sha256()
                with tar.extractfile(member) as f:
                    while block:=f.read(1048576):
                        digest.update(block)
                        ctx.check_cancel()
                if expected!=(name,digest.hexdigest()):
                    raise ValueError("Backup EML SHA-256 mismatch")
                expected=None
            elif name=="summary.json":
                summary=json.load(tar.extractfile(member))
    if expected or count!=total or summary!=dict(emails=total,hash_mismatch=0):
        raise ValueError("Incomplete backup")
