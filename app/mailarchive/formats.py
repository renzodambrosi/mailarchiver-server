"""Streaming mbox, gzip and ZIP64 exports, including multiple virtual folders."""
import gzip
import hashlib
import tempfile
import io
import os
import re
import tarfile
import zipfile
import uuid
from datetime import datetime,timezone
from email.utils import parseaddr
from contextlib import ExitStack
from pathlib import Path
from . import db,store
from .config import settings

FORMATS={"mbox":"mbox","mbox.gz":"mbox.gz","eml-folders":"zip","mbox-folders":"zip","tgz":"tar.gz"}


def mbox(out,row,raw):
    sender=parseaddr(row["from_addr"] or "")[1] or "MAILER-DAEMON"
    sender=re.sub(r"\s","_",sender)
    d=row["date"] or datetime.now(timezone.utc)
    out.write(f"From {sender} {d.astimezone(timezone.utc):%a %b %d %H:%M:%S %Y}\n".encode())
    # Delay only the leading greater-than count and a possible partial "From ".
    prefix=True
    arrows=0
    tail=b""
    newline=False
    for block in raw:
        if block: newline=block.endswith(b"\n")
        data=tail+block
        tail=b""
        if prefix:
            stripped=data.lstrip(b">")
            arrows+=len(data)-len(stripped)
            data=stripped
            if len(data)<5 and b"From ".startswith(data):
                tail=data
                continue
            if data.startswith(b"From "):
                arrows+=1
                data=data[5:]
                tail=b"From "
            while arrows:
                n=min(arrows,65536)
                out.write(b">"*n)
                arrows-=n
            if tail:
                out.write(tail)
                tail=b""
        last=data.rfind(b"\n")
        if last>=0:
            rest=data[last+1:]
            stripped=rest.lstrip(b">")
            prefix=len(stripped)<5 and b"From ".startswith(stripped)
            if prefix:
                arrows=len(rest)-len(stripped)
                tail=stripped
                data=data[:last+1]
        else:
            prefix=False
        if data:
            # At this point any prefix at index zero was handled above.
            out.write(re.sub(rb"\n(>*From )",rb"\n>\1",data))
    while arrows:
        n=min(arrows,65536)
        out.write(b">"*n)
        arrows-=n
    out.write(tail)
    out.write(b"\n" if newline else b"\n\n")


def verified(cur,row,ctx):
    digest=hashlib.sha256()
    for block in store.iter_raw(cur,row["id"]):
        view=memoryview(block)
        for start in range(0,len(view),1024**2):
            ctx.check_cancel()
            data=bytes(view[start:start+1024**2])
            digest.update(data)
            yield data
    if digest.hexdigest()!=row["raw_sha256"]:
        raise ValueError("Errore di integrità, esportazione interrotta")


def selection(ctx):
    from .archive import ensure_writable,_safe_name
    from .search import build_where
    fmt=ctx.params["format"]
    ensure_writable(settings.export_dir)
    prefix="selezione"
    if ctx.params.get("prefix")=="filtro":
        prefix="filtro-"+_safe_name(ctx.params.get("filter"),40)
    file=Path(settings.export_dir)/f"{prefix}-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.{FORMATS[fmt]}"
    tmp=file.with_name("."+file.name+".part")
    total=n=0
    try:
        with ExitStack() as stack:
            c=stack.enter_context(db.conn())
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            if "email_ids" in ctx.params and ctx.params["email_ids"] is not None:
                where,args="e.id=ANY(%(ids)s)",dict(ids=ctx.params["email_ids"])
            else:
                where,args=build_where(ctx.params["search"],c)
            tree=fmt.endswith("-folders")
            folder="coalesce(l.vfolder,'Archivio')" if tree else "'Archivio'::text"
            join="LEFT JOIN email_locations l ON l.email_id=e.id AND NOT l.hidden" if tree else ""
            if fmt=="tgz":
                folder="coalesce((SELECT vfolder FROM email_locations WHERE email_id=e.id AND NOT hidden ORDER BY id LIMIT 1),'Archivio')"
            query=f"""SELECT DISTINCT e.id,e.subject,e.date,e.from_addr,e.raw_sha256,{folder} AS folder
                FROM emails e {join} WHERE e.purged_at IS NULL AND {where} ORDER BY folder,e.id"""
            total=c.execute("SELECT COUNT(*) AS n FROM ("+query+") q",args).fetchone()["n"]
            if ctx.params.get("filter") and not tree and total!=len(set(args["ids"])):
                raise ValueError("Selezione cambiata, esportazione interrotta")
            ctx.update(progress=0,total=total,force=True)
            out=stack.enter_context(gzip.open(tmp,"wb") if fmt=="mbox.gz" else tmp.open("wb"))
            if tree:
                z=stack.enter_context(zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED))
            elif fmt=="tgz":
                tar=stack.enter_context(tarfile.open(fileobj=out,mode="w:gz"))
            stream=stack.enter_context(c.cursor(name="export_rows"))
            stream.execute(query,args)
            cur=stack.enter_context(c.cursor())
            current=box=None
            folders={}
            used=set()
            for row in stream:
                raw=verified(cur,row,ctx)
                vf=row["folder"]
                if vf not in folders:
                    clean="/".join(_safe_name(x,60) for x in vf.split("/"))
                    unique=clean
                    while unique.casefold() in used:
                        unique=clean+"-"+uuid.uuid4().hex[:8]
                    used.add(unique.casefold())
                    folders[vf]=unique
                dest=folders[vf]
                fn=f"{dest}/{row['id']}-{_safe_name(row['subject'])}.eml"
                if fmt=="eml-folders":
                    with z.open(fn,"w",force_zip64=True) as entry:
                        for block in raw:
                            entry.write(block)
                elif fmt=="mbox-folders":
                    if current!=vf:
                        if box:
                            box.close()
                        box=stack.enter_context(z.open(dest+".mbox","w",force_zip64=True))
                        current=vf
                    mbox(box,row,raw)
                elif fmt=="tgz":
                    entry=tarfile.TarInfo(fn)
                    with tempfile.SpooledTemporaryFile(max_size=8*1024**2,dir=settings.work_dir) as spool:
                        for block in raw:
                            spool.write(block)
                        entry.size=spool.tell()
                        spool.seek(0)
                        tar.addfile(entry,spool)
                else:
                    mbox(out,row,raw)
                n+=1
                ctx.update(progress=n,message=f"Esportate {n}/{total}")
        os.replace(tmp,file)
    finally:
        tmp.unlink(missing_ok=True)
    return dict(file=file.name,emails=n,size=file.stat().st_size),f"Creato {file.name} · {n} copie"
