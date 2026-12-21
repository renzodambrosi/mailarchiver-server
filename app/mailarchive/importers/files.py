"""Importazione da file e cartelle: eml, emlx, mbox (anche Google Takeout), msg, pst/ost, zip/tar."""
from __future__ import annotations

import logging
import gzip
from pathlib import Path
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from email import policy
from email.message import EmailMessage
from email.utils import format_datetime

from .. import db, takeout
from ..config import settings
from ..jobs import JobCtx
from ..store import store_message

log = logging.getLogger(__name__)

EML_EXT = {".eml", ".email", ".mht", ".rfc822", ".txt"}
MBOX_EXT = {".mbox", ".mbx", ".mbs"}
ARCH_EXT = (".zip", ".tgz", ".tar.gz", ".tar", ".tar.bz2", ".tbz2", ".tar.xz")
HDR_RE = re.compile(rb"^[A-Za-z0-9-]{1,76}:[ \t]?")
MBOXRD = os.environ.get("MBOX_FORMAT", "mboxrd").lower() == "mboxrd"
_FROM_ESC = re.compile(rb"^>(>*From )")


class Importer:
    def __init__(self, ctx: JobCtx | None, label_root: str = "Gmail"):
        self.ctx = ctx
        self.gmail_id = getattr(ctx,"params",{}).get("gmail_account_id")
        self.latest = 0
        self.position=None
        # cartella sotto cui vanno le etichette di Google Takeout ("Gmail" o la destinazione scelta)
        self.label_root = label_root
        self.new = self.dup = self.errors = 0
        self.bytes_done = 0
        self.deleted = self.orphans = 0
        self._pending = 0
        self._conn_cm = db.conn()
        self.conn = self._conn_cm.__enter__()

    def close(self):
        try:
            self.conn.commit()
        finally:
            self._conn_cm.__exit__(None, None, None)

    def mailbox(self,raw,folder,source,filename=""):
        head=re.split(rb"\r?\n\r?\n",raw,maxsplit=1)[0]
        m=re.search(rb"(?im)^X-Mozilla-Status:[ \t]*([a-f0-9]{4})[ \t]*\r?$",head)
        status=int(m[1],16) if m else 0
        match=re.search(r"[:!]2,([A-Za-z]*)$",filename)
        flags=match[1] if match else ""
        if "T" in flags or status&8:
            self.deleted+=1
            return
        if not re.search(rb"(?im)^(from|to|date|subject|message-id|received|return-path|content-type):",head):
            if filename:
                self.errors+=1
                return
        self.ingest(raw,folder,source,flags={"seen":bool(status&1 or "S" in flags),
                                          "flagged":bool(status&4 or "F" in flags)})

    def ingest(self, raw: bytes, vfolder: str, source_path: str, flags=None, internal_date=None):
        if self.position and not self.position.process(raw):
            self.ctx.check_cancel()
            return
        locs = [{"vfolder": v, "source_type": "file", "source_path": source_path} for v in self._vfolders(raw, vfolder)]
        if self.gmail_id:
            if b"\n\n" not in raw and b"\r\n\r\n" not in raw:
                self.errors+=1
            for loc in locs:
                loc.update(source_type="takeout",account_id=self.gmail_id)
            if not self.ctx.params.get("takeout_start"):
                self.latest=max(self.latest,takeout.received(raw))
        try:
            with self.conn.transaction():
                with self.conn.cursor() as cur:
                    mid, is_new = store_message(cur, raw, locs, internal_date=internal_date, flags=flags)
                    if is_new and self.ctx:
                        cur.execute('UPDATE emails SET intake=%s WHERE id=%s',(self.ctx.id,mid))
            if is_new:
                self.new += 1
            else:
                self.dup += 1
        except Exception as e:  # noqa: BLE001
            self.errors += 1
            log.exception("Error importing %s", source_path)
            if self.ctx:
                self.ctx.log(f"ERRORE {source_path}: {e}")
        self._pending += 1
        if self._pending >= 50:
            if self.position: self.position.save(self)
            self.conn.commit()
            self._pending = 0
            if self.position: self.conn.execute("SELECT 1")
        if self.ctx:
            self.ctx.messages+=1
            self.ctx.update(progress=self.bytes_done, message=self.summary())

    def _vfolders(self, raw: bytes, vfolder: str) -> list[str]:
        """Google Takeout: X-Gmail-Labels diventa una cartella per etichetta."""
        head = raw[:16384]
        m = re.search(rb"(?mi)^X-Gmail-Labels:(.*(?:\r?\n[ \t].*)*)", head)
        if not m:
            return [vfolder]
        val = re.sub(rb"\r?\n[ \t]", b" ", m.group(1)).decode("utf-8", "replace").strip()
        labels = [x.strip().strip('"') for x in re.findall(r'"[^"]*"|[^,]+', val)]
        labels = [x for x in labels if x]
        return [f"{self.label_root}/{x}" for x in labels] or [vfolder]

    def summary(self) -> str:
        return f"nuove {self.new}, già presenti {self.dup}, errori {self.errors}"


# ----------------------------------------------------------------------

def iter_mbox(f,position=None):
    buf: list[bytes] = []
    started = False
    prev_blank = True
    for line in f:
        if line.startswith(b"From ") and (prev_blank or not started):
            if started:
                if position: position.offset=f.tell()-len(line)
                yield _finish(buf)
            buf, started, prev_blank = [], True, False
            continue
        if started:
            if MBOXRD and line.startswith(b">") and _FROM_ESC.match(line):
                line = line[1:]
            buf.append(line)
        prev_blank = line in (b"\n", b"\r\n")
    if started and buf:
        if position: position.offset=f.tell()
        yield _finish(buf)


def _finish(buf):
    msg = b"".join(buf)
    if msg.endswith(b"\r\n\r\n"):
        msg = msg[:-2]
    elif msg.endswith(b"\n\n"):
        msg = msg[:-1]
    return msg


def emlx_stream(f):
    line=f.readline(32).strip()
    if not line.isdigit() or int(line)>512*1024*1024:
        raise ValueError("Dimensione fuori limite")
    data=f.read(int(line))
    if len(data)!=int(line):
        raise ValueError("File incompleto")
    return data


def read_emlx(path) -> bytes:
    with open(path,"rb") as f:
        return emlx_stream(f)


def msg_to_eml(path_or_data) -> bytes:
    import extract_msg

    m = extract_msg.openMsg(path_or_data)
    try:
        return _msg_obj_to_eml(m).as_bytes(policy=policy.SMTP)
    finally:
        try:
            m.close()
        except Exception:  # noqa: BLE001
            pass


def _msg_obj_to_eml(m) -> EmailMessage:
    out = EmailMessage()
    hdr = getattr(m, "header", None)
    copied = set()
    if hdr is not None:
        for k, v in hdr.items():
            kl = k.lower()
            if kl.startswith("content-") or kl == "mime-version":
                continue
            try:
                out[k] = v
                copied.add(kl)
            except Exception:  # noqa: BLE001
                pass

    def put(name, value):
        if value and name.lower() not in copied:
            try:
                out[name] = str(value).replace("\r", " ").replace("\n", " ")
            except Exception:  # noqa: BLE001
                pass

    put("From", getattr(m, "sender", None))
    put("To", getattr(m, "to", None))
    put("Cc", getattr(m, "cc", None))
    put("Bcc", getattr(m, "bcc", None))
    put("Subject", getattr(m, "subject", None))
    d = getattr(m, "date", None)
    if d is not None and "date" not in copied:
        try:
            out["Date"] = format_datetime(d) if hasattr(d, "tzinfo") else str(d)
        except Exception:  # noqa: BLE001
            pass
    put("Message-ID", getattr(m, "messageId", None))

    body = getattr(m, "body", None) or ""
    html = None
    try:
        html = m.htmlBody
    except Exception:  # noqa: BLE001
        html = None
    out.set_content(body if isinstance(body, str) else body.decode("utf-8", "replace"))
    if html:
        if isinstance(html, bytes):
            html = html.decode("utf-8", "replace")
        out.add_alternative(html, subtype="html")

    for att in getattr(m, "attachments", []) or []:
        try:
            data = att.data
            name = getattr(att, "longFilename", None) or getattr(att, "shortFilename", None) or "allegato"
            if data is None:
                continue
            if not isinstance(data, (bytes, bytearray)):  # messaggio .msg incorporato
                inner = _msg_obj_to_eml(data)
                out.add_attachment(inner, filename=name if name.endswith(".eml") else name + ".eml")
                continue
            mime = getattr(att, "mimetype", None) or "application/octet-stream"
            maintype, _, subtype = mime.partition("/")
            kwargs = {"filename": name}
            cid = getattr(att, "contentId", None) or getattr(att, "cid", None)
            if cid:
                kwargs["cid"] = f"<{cid}>"
            out.add_attachment(bytes(data), maintype=maintype or "application",
                               subtype=subtype or "octet-stream", **kwargs)
        except Exception as e:  # noqa: BLE001
            log.warning("Cannot convert MSG attachment: %s", e)
    return out


def looks_like_eml(path) -> bool:
    try:
        with open(path, "rb") as f:
            head = f.read(2048)
    except OSError:
        return False
    if head.startswith(b"From "):
        return False
    lines = head.splitlines()[:3]
    return bool(lines) and all(HDR_RE.match(l) or l[:1] in (b" ", b"\t") for l in lines if l)


def is_mbox(path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(5) == b"From "
    except OSError:
        return False


def _safe_extract(archive, dest, ctx=None):
    root=Path(dest).resolve()
    try:
        with zipfile.ZipFile(archive) as z:
            total=sum(x.file_size for x in z.infolist())
            done=0
            for info in z.infolist():
                target=(root/info.filename).resolve()
                if target==root or not target.is_relative_to(root):
                    continue
                if ctx:
                    ctx.check_cancel()
                if info.is_dir():
                    target.mkdir(parents=True,exist_ok=True)
                    continue
                target.parent.mkdir(parents=True,exist_ok=True)
                with z.open(info) as source,target.open("wb") as out:
                    while chunk:=source.read(1024*1024):
                        out.write(chunk)
                        done+=len(chunk)
                        if ctx:
                            ctx.zip_progress=dict(done=done,total=total,file=info.filename[:512])
                            ctx.update(message="Estrazione ZIP")
    finally:
        if ctx:
            ctx.zip_progress=None


def _walk_size(path):
    if os.path.isfile(path):
        return os.path.getsize(path)
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return total


def maildir(root):
    cur,new,tmp=(root/x for x in ("cur","new","tmp"))
    real=lambda p: p.is_dir() and not p.is_symlink()
    if not real(cur) and not real(new):
        return False
    if real(tmp) or (real(cur) and real(new)) or Path(str(root)+".msf").is_file():
        return True
    return any(p.is_file() and not p.is_symlink() and looks_like_eml(p)
               for d in (cur,new) if real(d) for p in d.iterdir())


def offline(p):
    return not p.is_symlink() and (maildir(p) if p.is_dir() else
        p.is_file() and p.stat().st_size>0 and (is_mbox(p) or looks_like_eml(p)))


def bucket_files(imp,items,vf):
    for item in items:
        if item.name.startswith(".") or item.is_symlink() or not item.is_file():
            continue
        if imp.ctx:
            imp.ctx.check_cancel()
        imp.bytes_done+=item.stat().st_size
        imp.mailbox(item.read_bytes(),vf,str(item),item.name)


def import_path(imp: Importer, path: str, vfolder: str):
    src=Path(path)
    if src.suffix.lower()==".msf" and src.is_file():
        src=src.with_suffix("")
        if not offline(src):
            raise ValueError("Indice MSF senza archivio offline")
        vfolder=vfolder.removesuffix(".msf")
    single=src.is_file()
    bucket=src.parent if single else src
    if bucket.name in ("cur","new","tmp") and maildir(bucket.parent):
        if bucket.name!="tmp":
            vf=vfolder if getattr(imp.ctx,"params",{}).get("explicit_vfolder") else "Import/"+bucket.parent.name
            bucket_files(imp,[src] if single else bucket.iterdir(),vf)
        return
    if single:
        import_file(imp,str(src),vfolder)
        return
    vfolder=vfolder.removesuffix(".sbd")
    for root,dirs,files in os.walk(src):
        root=Path(root)
        dirs[:]=sorted(d for d in dirs if not (root/d).is_symlink())
        rel=root.relative_to(src)
        vf="/".join([vfolder]+[x.removesuffix(".sbd") for x in rel.parts])
        if maildir(root):
            for bucket in ("cur","new","tmp"):
                if bucket in dirs:
                    dirs.remove(bucket)
                    if bucket!="tmp":
                        bucket_files(imp,(root/bucket).iterdir(),vf)
        for fn in sorted(files):
            file=root/fn
            if file.is_symlink() or not file.is_file():
                continue
            if fn.lower().endswith(".msf"):
                if not offline(file.with_suffix("")):
                    imp.orphans+=1
                continue
            if fn.lower().endswith((".sqlite",".sqlite3",".db")) or fn.startswith("."):
                continue
            if imp.ctx:
                imp.ctx.check_cancel()
            import_file(imp,str(file),vf)


def import_tar(imp, fp, vfolder):
    # Sequential access. Only formats requiring a path use a single temporary file.
    from pathlib import PurePosixPath
    base=imp.bytes_done
    from ..protection import archive_stream
    with open(fp,"rb") as source, archive_stream(source,imp.ctx) as archive:
        for entry in archive:
            if imp.ctx:
                imp.ctx.check_cancel()
            path=PurePosixPath(entry.name)
            if not entry.isfile() or path.is_absolute() or ".." in path.parts or path.suffix.lower()==".msf":
                continue
            if imp.ctx:
                imp.ctx.tar_entry=entry.name[:512]
                imp.ctx.update(progress=base+source.tell(),message=imp.summary())
            folder="/".join([vfolder]+[x.removesuffix(".sbd") for x in path.parts[:-1]])
            with archive.extractfile(entry) as stream:
                ext=path.suffix.lower()
                if path.parent.name=="tmp" or path.name.startswith("."):
                    continue
                if path.parent.name in ("cur","new"):
                    imp.mailbox(stream.read(),folder.rsplit("/",1)[0],entry.name,path.name)
                elif ext==".emlx":
                    imp.ingest(emlx_stream(stream),folder,entry.name)
                elif ext==".msg":
                    imp.ingest(msg_to_eml(stream.read()),folder,entry.name)
                elif path.name.lower().endswith((".mbox.gz",".mbx.gz")):
                    with gzip.GzipFile(fileobj=stream) as nested:
                        for raw in iter_mbox(nested):
                            imp.bytes_done=base+source.tell()
                            imp.mailbox(raw,folder+"/"+path.stem,entry.name)
                elif ext in MBOX_EXT or stream.peek(5).startswith(b"From "):
                    for raw in iter_mbox(stream):
                        imp.bytes_done=base+source.tell()
                        imp.mailbox(raw,folder+"/"+path.stem,entry.name)
                elif ext in EML_EXT or (not ext and HDR_RE.match(stream.peek(100))):
                    imp.ingest(stream.read(),folder,entry.name)
                elif ext in (".pst",".ost",".zip") or path.name.lower().endswith(ARCH_EXT):
                    with tempfile.TemporaryDirectory(dir=settings.work_dir) as tmp:
                        target=os.path.join(tmp,path.name)
                        with open(target,"wb") as out:
                            while chunk:=stream.read(1024**2):
                                out.write(chunk)
                                if imp.ctx:
                                    imp.ctx.check_cancel()
                        import_file(imp,target,folder)
                elif imp.gmail_id and path.name.lower()!="archive_browser.html":
                    imp.errors+=1
                    if imp.ctx: imp.ctx.log("Takeout: "+entry.name)
            imp.bytes_done=base+source.tell()
    imp.bytes_done=base
    if imp.ctx:
        imp.ctx.tar_entry=None


def import_file(imp: Importer, fp: str, vfolder: str):
    low = fp.lower()
    ext = os.path.splitext(low)[1]
    size = os.path.getsize(fp) if os.path.exists(fp) else 0
    try:
        if low.endswith((".mbox.gz",".mbx.gz")):
            base=imp.bytes_done
            with open(fp,"rb") as source,gzip.GzipFile(fileobj=source) as stream:
                for raw in iter_mbox(stream):
                    imp.bytes_done=base+source.tell()
                    imp.mailbox(raw,vfolder+"/"+Path(fp).stem,fp)
            imp.bytes_done=base
            return
        if low.endswith(ARCH_EXT[1:]):
            import_tar(imp,fp,vfolder)
            return
        if low.endswith(ARCH_EXT):
            tmp = tempfile.mkdtemp(dir=settings.work_dir if os.path.isdir(settings.work_dir) else None)
            try:
                if imp.ctx:
                    imp.ctx.log(f"estraggo archivio {fp}")
                _safe_extract(fp, tmp, imp.ctx)
                base = imp.bytes_done
                name = os.path.basename(fp).split(".")[0]
                import_path(imp, tmp, f"{vfolder}/{name}")
                imp.bytes_done = base
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            return
        if ext in (".pst", ".ost"):
            import_pst(imp, fp, vfolder)
        elif ext == ".msg":
            imp.ingest(msg_to_eml(fp), vfolder, fp)
        elif ext == ".emlx":
            imp.ingest(read_emlx(fp), vfolder, fp)
        elif ext in MBOX_EXT or is_mbox(fp):
            name = os.path.basename(fp)
            for e in MBOX_EXT:
                if name.lower().endswith(e):
                    name = name[: -len(e)]
            vf = f"{vfolder}/{name}"
            base = imp.bytes_done
            with open(fp, "rb") as f:
                pos=imp.position if imp.position and fp==imp.position.path else None
                if pos: f.seek(pos.offset)
                for raw in iter_mbox(f,pos):
                    imp.bytes_done = base + f.tell()
                    imp.mailbox(raw, vf, fp)
                    if imp.ctx:
                        imp.ctx.check_cancel()
            imp.bytes_done = base
        elif ext in EML_EXT or looks_like_eml(fp):
            with open(fp, "rb") as f:
                imp.ingest(f.read(), vfolder, fp)
        else:
            if imp.ctx:
                imp.ctx.log(f"ignorato (formato non riconosciuto): {fp}")
            if imp.gmail_id and not low.endswith("archive_browser.html"): imp.errors+=1
    finally:
        imp.bytes_done += size
        if imp.ctx:
            imp.ctx.update(progress=imp.bytes_done, message=imp.summary())


def import_pst(imp: Importer, fp: str, vfolder: str):
    if not shutil.which("readpst"):
        raise RuntimeError("readpst non installato")
    tmp = tempfile.mkdtemp(dir=settings.work_dir if os.path.isdir(settings.work_dir) else None)
    try:
        if imp.ctx:
            imp.ctx.log(f"converto PST {fp} con readpst")
        r = subprocess.run(
            ["readpst", "-e", "-D", "-8", "-b", "-q", "-t", "e", "-o", tmp, fp],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            raise RuntimeError(f"readpst: {r.stderr.strip()[:500]}")
        name = os.path.splitext(os.path.basename(fp))[0]
        base = imp.bytes_done
        for root, dirs, files in os.walk(tmp):
            dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(root,d)))
            if "cur" in dirs and "new" in dirs and "tmp" in dirs:
                dirs.remove("tmp")
            rel = os.path.relpath(root, tmp)
            vf = f"{vfolder}/{name}" if rel == "." else f"{vfolder}/{name}/{rel}"
            for fn in sorted(files, key=lambda x: (len(x), x)):
                p = os.path.join(root, fn)
                with open(p, "rb") as f:
                    data = f.read()
                if data.startswith(b"From "):
                    for raw in iter_mbox(iter(data.splitlines(keepends=True))):
                        imp.mailbox(raw, vf, fp)
                else:
                    imp.ingest(data, vf, fp)
                if imp.ctx:
                    imp.ctx.check_cancel()
        imp.bytes_done = base
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_import_job(ctx: JobCtx):
    path = ctx.params["path"]
    vfolder = ctx.params.get("vfolder") or f"Import/{os.path.basename(path.rstrip('/')) or 'file'}"
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    ctx.update(total=_walk_size(path), progress=0, message="avvio", force=True)
    imp = Importer(ctx, label_root=vfolder if ctx.params.get("explicit_vfolder") else "Gmail")
    try:
        if imp.gmail_id:
            takeout.volumes(path)
        from ..recovery import Position
        if isinstance(getattr(ctx,"job",None),dict):
            imp.position=Position(imp)
            imp.conn.execute("SELECT 1")
        if imp.position and ctx.params.get("cache_stream") and os.path.isfile(path) and path.lower().endswith(ARCH_EXT+(".mbox.gz",".mbx.gz")):
            from .cache import import_cached
            imp.position.cache=True
            import_cached(imp,path,vfolder,import_path)
        else:
            import_path(imp, path, vfolder)
        if imp.position and imp.position.skip:
            raise ValueError("Incomplete import prefix")
    finally:
        imp.close()
    if ctx.params.get("delete_after"):
        shutil.rmtree(path, ignore_errors=True) if os.path.isdir(path) else os.remove(path)
    ctx.update(progress=ctx.total, force=True)
    extra={}
    if imp.gmail_id:
        ctx.check_cancel()
        with db.conn() as c:
            stamp=takeout.finish(c,imp,ctx.params)
        extra["takeout_cursor_at"]=stamp
        ctx.log("Gmail · "+stamp if stamp else "Gmail · sincronizzazione invariata")
    return {**extra,"new": imp.new, "duplicates": imp.dup, "errors": imp.errors,"deleted":imp.deleted,"orphans":imp.orphans}, imp.summary()+f" · eliminati ignorati {imp.deleted} · MSF senza posta {imp.orphans}"
