"""Resumable, bounded chunks on the tenant's own volume."""
import asyncio
import hashlib
import json
import os
import re
import secrets
from pathlib import Path
from fastapi import APIRouter,HTTPException,Request
from .config import settings
from . import jobs
from .util import encrypt

router=APIRouter()
chunk=8*1024*1024
lock=asyncio.Lock()
uploads=Path(settings.data_dir)/"uploads"


def files(key):
    if not re.fullmatch("[0-9a-f]{64}",key):
        raise HTTPException(400,"ID non valido")
    return uploads/(key+".json"),uploads/(key+".part")


@router.post("/api/uploads")
async def start(data:dict):
    name=str(data["name"])
    size=int(data["size"])
    if not 0<size<=int(os.getenv("UPLOAD_MAX_GB","150"))*1024**3:
        raise HTTPException(413,"Dimensione fuori limite")
    if not name or name.startswith(".") or re.search(r"[/\\\x00-\x1f]",name) or len(name.encode())>210:
        raise HTTPException(400,"Nome non valido")
    from .capacity import check
    from starlette.concurrency import run_in_threadpool
    try:
        await run_in_threadpool(check,fresh=True)
    except OSError as exc:
        raise HTTPException(413,str(exc)) from exc
    meta=dict(name=name,size=size,stamp=int(data["stamp"]),sample=str(data["sample"])[:128])
    key=hashlib.sha256(json.dumps(meta).encode()).hexdigest()
    info,part=files(key)
    async with lock:
        uploads.mkdir(exist_ok=True)
        if not info.exists():
            info.write_text(json.dumps(meta))
        part.touch(exist_ok=True)
        return {"id":key,"offset":part.stat().st_size,"chunk":chunk}


@router.put("/api/uploads/{key}")
async def append(key:str,offset:int,req:Request):
    info,part=files(key)
    async with lock:
        if not info.is_file() or offset!=part.stat().st_size:
            raise HTTPException(409,"Riprendi selezionando di nuovo il file")
        limit=min(chunk,json.loads(info.read_text())["size"]-offset)
        from .capacity import check
        from starlette.concurrency import run_in_threadpool
        try:
            await run_in_threadpool(check,limit,fresh=True)
        except OSError as exc:
            raise HTTPException(413,str(exc)) from exc
        with part.open("ab") as f:
            n=0
            async for buf in req.stream():
                n+=len(buf)
                if n>limit:
                    raise HTTPException(413,"Blocco troppo grande")
                await asyncio.to_thread(f.write,buf)
        return {"offset":offset+n}


@router.delete("/api/uploads/{key}")
async def discard(key:str):
    async with lock:
        for path in files(key):
            path.unlink(missing_ok=True)
    return {"ok":True}


@router.post("/api/uploads/{key}/finish")
async def finish(key:str,data:dict):
    info,part=files(key)
    async with lock:
        if not info.is_file():
            raise HTTPException(404)
        meta=json.loads(info.read_text())
        if part.stat().st_size!=meta["size"]:
            raise HTTPException(409,"File incompleto")
        target=Path(settings.import_roots[0]["path"])/(secrets.token_hex(5)+"-"+meta["name"])
        part.rename(target)
        info.unlink()
    return {"path":target.name}


@router.post("/api/light")
def migrate(data:dict):
    from .web import _resolve_import_path
    p=Path(_resolve_import_path("1",str(data["path"])))
    if not p.is_file() or p.suffix.lower() not in (".sqlite",".sqlite3",".db"):
        raise HTTPException(400,"Seleziona un backup SQLite di Mail Archiver Light")
    restore=data.get("restore_filters") is True
    if restore and data.get("confirm_filters") is not True:
        raise HTTPException(400,"Conferma il ripristino dei filtri attivi")
    # Keep keys out of job parameters, logs and exports.
    secret=data.get("key") or ""
    if len(secret)>100:
        raise HTTPException(400,"Chiave non valida")
    nonce=secrets.token_hex(24)
    certs=data.get("certs",{})
    if not isinstance(certs,dict) or len(json.dumps(certs))>8*1024*1024:
        raise HTTPException(400,"Certificati non validi")
    password=data.get("portable_password") or ""
    if password and (secret or not 12<=len(password)<=256):
        raise HTTPException(400,"Parametri non validi")
    if secret or certs or password:
        (Path(settings.data_dir)/nonce).write_text(encrypt({"key":secret,"certs":certs,"password":password}))
    return {"job_id":jobs.enqueue("light",{"path":str(p),"ticket":nonce,"display":p.name,
                "restore_filters":restore,"restore_pending":data.get("restore_pending",True) is True})}
