"""Optional per-job cache. Seek to committed record boundaries after a crash."""
import hashlib
import json
import os
from pathlib import Path
from ..config import settings


def import_cached(imp,path,folder,load):
    ctx=imp.ctx
    pos=imp.position
    cache=Path(settings.work_dir)/f"resume-{ctx.id}-{pos.signature}"
    partial=cache.with_suffix(".part")
    try:
        if not cache.is_file():
            ctx.update(message="1/2 · Cache",force=True)
            partial.unlink(missing_ok=True)
            with os.fdopen(os.open(partial,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"wb") as stream:
                def stage(raw,vfolder,source_path,flags=None,internal_date=None):
                    ctx.check_cancel()
                    meta=[len(raw),vfolder,str(source_path),flags,internal_date,hashlib.sha256(raw).hexdigest()]
                    stream.write(json.dumps(meta).encode()+b"\n")
                    stream.write(raw)
                original=imp.ingest
                try:
                    imp.ingest=stage
                    load(imp,path,folder)
                finally:
                    imp.ingest=original
                if imp.errors or imp.orphans:
                    raise ValueError("Incomplete cache")
                stream.flush()
                os.fsync(stream.fileno())
            partial.replace(cache)
        length=cache.stat().st_size
        if not 0<=pos.offset<=length:
            raise ValueError("Invalid cache offset")
        ctx.update(total=length,progress=pos.offset,message="2/2 · Import",force=True)
        with cache.open("rb") as stream:
            stream.seek(pos.offset)
            while line:=stream.readline(1024**2):
                ctx.check_cancel()
                size,vf,source,flags,internal,digest=json.loads(line)
                if not 0<=size<=length-stream.tell():
                    raise ValueError("Invalid cache record")
                raw=stream.read(size)
                if hashlib.sha256(raw).hexdigest()!=digest:
                    raise ValueError("Invalid cache digest")
                pos.offset=imp.bytes_done=stream.tell()
                imp.ingest(raw,vf,source,flags,internal)
    finally:
        partial.unlink(missing_ok=True)
        cache.unlink(missing_ok=True)
