"""Esportazione/importazione dell'intero archivio in un formato portabile.

Formato (tar, opzionalmente gzip):
  manifest.json                   formato, versione, data
  emails/<n>.json                 metadati: flag, cartelle/provenienza, testo estratto per parte (OCR incluso)
  emails/<n>.eml                  messaggio ricostruito byte per byte (sha256 verificato)
  accounts.json                   configurazione account IMAP (senza password/token)
  summary.json                    conteggi finali

L'importazione in una nuova istanza non ripete OCR/estrazione: usa il testo salvato.
"""
from __future__ import annotations

import base64
import hashlib
import mmap
from contextlib import contextmanager
import tempfile
import io
import json
import os
import tarfile
import time
from datetime import datetime

from . import db,portable
from .util import decrypt
from .config import settings
from .jobs import JobCtx
from .store import iter_raw, store_message, sha256

FORMAT = "mailarchive-export"
VERSION = 1


def _add(tar: tarfile.TarFile, name: str, data: bytes, mtime=None):
    ti = tarfile.TarInfo(name)
    ti.size = len(data)
    ti.mtime = int(mtime or time.time())
    tar.addfile(ti, io.BytesIO(data))


def _jdump(o) -> bytes:
    return json.dumps(o, ensure_ascii=False, default=str).encode()


def export_job(ctx: JobCtx):
    if ctx.params.get("sqlite"):
        from .light_export import export_sqlite
        return export_sqlite(ctx)
    from .archive import ensure_writable

    ensure_writable(settings.export_dir)
    gz = ctx.params.get("compress", True)
    from . import protection
    auto=ctx.params.get("maintenance",False)
    prefix="mailarchive-auto-" if auto else "mailarchive-"
    name = prefix+f"{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.tar" + (".gz" if gz else "")
    tmp = os.path.join(settings.export_dir, "." + name + ".part")
    final = os.path.join(settings.export_dir, name)
    bad = n = 0
    with db.conn() as c:
        total = c.execute("SELECT count(*) AS n FROM emails").fetchone()["n"]
        accounts = c.execute(
            "SELECT id, name, provider, host, port, use_ssl, tls_verify, username, auth_type, folders_exclude,"
            "sync_minutes,sync_days,auto_filters,retention_mode,retention_days,retention_scope,"
            "plain_imap,takeout_at,sync_cursor,last_sync_at,last_check_at FROM accounts"
        ).fetchall()
        for account in accounts:
            account["folder_state"]=c.execute("SELECT name,uidvalidity,last_uid FROM account_folders WHERE account_id=%s",
                                              (account["id"],)).fetchall()
        keys={}
        if ctx.params.get("ticket"):
            for item in c.execute("SELECT id,secret_enc,oauth_enc FROM accounts"):
                keys[str(item["id"])]=dict(password=decrypt(item["secret_enc"]),oauth=decrypt(item["oauth_enc"]))
    accnames = {a["id"]: a["name"] for a in accounts}
    ctx.update(total=total, progress=0, force=True)
    with tarfile.open(tmp, "w:gz" if gz else "w", compresslevel=5) if gz else tarfile.open(tmp, "w") as tar:
        _add(tar, "manifest.json", _jdump({"format": FORMAT, "version": VERSION, "created": datetime.now(),
                                           "emails": total}))
        _add(tar,"accounts.json",_jdump(accounts))
        if keys:
            _add(tar,"vault.bin",portable.pack(accounts,keys,decrypt(ctx.params["ticket"])))
        last_id = 0
        while True:
            with db.conn() as c:
                ids = [r["id"] for r in c.execute(
                    "SELECT id FROM emails WHERE id > %s ORDER BY id LIMIT 200", (last_id,)).fetchall()]
                if not ids:
                    break
                for eid in ids:
                    last_id = eid
                    with tempfile.SpooledTemporaryFile(max_size=8*1024**2,dir=settings.work_dir) as raw:
                        with c.cursor() as cur:
                            e = cur.execute(
                                """SELECT raw_sha256, raw_size, seen, flagged, imported_at, purged_at, purged_headers,
                                          preview, message_id, msgid_norm, date, date_header, subject, from_addr, to_addrs,
                                          cc_addrs, bcc_addrs, reply_to, in_reply_to, references_hdr, attachments,
                                          attachment_count, lang
                                   FROM emails WHERE id=%s""", (eid,)).fetchone()
                            e["originals"]=[r["original_sha"] for r in cur.execute(
                                "SELECT original_sha FROM stripped_messages WHERE email_id=%s",(eid,))]
                            locs = cur.execute(
                                """SELECT vfolder, source_type, source_path, account_id, folder, uidvalidity, uid,
                                          internal_date, remote_deleted_at, hidden FROM email_locations WHERE email_id=%s""",
                                (eid,)).fetchall()
                            for l in locs:
                                l["account"] = accnames.get(l.pop("account_id"))
                            if e["purged_at"]:
                                # cestino locale: solo i dati identificativi
                                meta = {k: v for k, v in e.items() if k != "purged_headers"}
                                meta["purged_headers_b64"] = base64.b64encode(bytes(e["purged_headers"] or b"")).decode()
                                meta["locations"] = locs
                                _add(tar, f"emails/{eid}.purged.json", _jdump(meta))
                                n += 1
                                continue
                            digest=hashlib.sha256()
                            for block in iter_raw(cur,eid):
                                digest.update(block)
                                raw.write(block)
                            if digest.hexdigest() != e["raw_sha256"]:
                                bad += 1
                                ctx.log(f"ATTENZIONE: email {eid} non corrisponde all'hash originale")
                            parts = cur.execute(
                                """SELECT path, text_content, text_lang, ocr, extract_method, extract_status
                                   FROM mime_parts WHERE email_id=%s AND kind='leaf'
                                     AND extract_status IN ('done','skipped','error')""",
                                (eid,)).fetchall()
                        meta = {
                            "sha256": e["raw_sha256"], "originals": e["originals"], "seen": e["seen"], "flagged": e["flagged"],
                            "imported_at": e["imported_at"], "locations": locs,
                            "parts": {p["path"]: {"text": p["text_content"], "lang": p["text_lang"], "ocr": p["ocr"],
                                                  "method": p["extract_method"], "status": p["extract_status"]}
                                      for p in parts},
                        }
                        _add(tar, f"emails/{eid}.json", _jdump(meta))
                        info=tarfile.TarInfo(f"emails/{eid}.eml")
                        info.size=raw.tell()
                        info.mtime=int(time.time())
                        raw.seek(0)
                        tar.addfile(info,raw)
                    n += 1
            ctx.update(progress=n, message=f"esportate {n}/{total}")

        with db.conn() as c:
            _add(tar,"smart.json",_jdump(c.execute("SELECT name,criteria::json AS criteria FROM smart_folders ORDER BY name").fetchall()))
            _add(tar, "folders.json", _jdump([r["path"] for r in c.execute("SELECT path FROM folders ORDER BY path")]))
            _add(tar, "folder_moves.json", _jdump(c.execute("SELECT src, dst FROM folder_moves ORDER BY src").fetchall()))
            accn = {a["id"]: a["name"] for a in c.execute("SELECT id, name FROM accounts").fetchall()}
            if ctx.params.get("pending"):
                from . import pending
                pending.save(tar,c,ctx,_add,_jdump,accn)
            flts = c.execute("""SELECT name, position, enabled, criteria, actions, matched_total, last_matched_at, created_at FROM filters
                                ORDER BY position, id""").fetchall()
            for f in flts:
                for a in f["actions"] or []:
                    if a.get("type") == "del":
                        a["params"]["account"] = accn.get(a["params"].get("account_id"))
            _add(tar, "filters.json", _jdump(flts))
            with c.cursor(name="snapshot_jobs") as rows:
                rows.execute("""SELECT id,type,status,progress,total,message,right(log,200000) AS log,
                              created_at,started_at,finished_at FROM jobs
                              WHERE status IN ('done','cancelled','error') ORDER BY id""")
                batch=0
                while records:=rows.fetchmany(32):
                    ctx.check_cancel()
                    _add(tar,f"history/{batch}.json",_jdump(records))
                    batch+=1
        _add(tar, "summary.json", _jdump({"emails": n, "hash_mismatch": bad}))
    try:
        protection.verify(tmp,ctx,n)
        os.replace(tmp, final)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    if auto:
        protection.rotate(name)
    return {"file": name, "emails": n, "hash_mismatch": bad}, f"creato {name}: {n} email"



@contextmanager
def archive_message(source,size,check):
    if size<=8*1024**2:
        yield source.read()
        return
    with tempfile.TemporaryFile(dir=settings.work_dir) as file:
        while block:=source.read(1024**2):
            check()
            file.write(block)
        if file.tell()!=size:
            raise ValueError("Incomplete EML")
        file.flush()
        data=mmap.mmap(file.fileno(),0,access=mmap.ACCESS_READ)
        try:
            yield memoryview(data)
        finally:
            del data


def import_archive_job(ctx: JobCtx):
    path = ctx.params["path"]
    ctx.update(total=os.path.getsize(path), progress=0, force=True)
    new = dup = err = 0
    with db.conn() as c:
        accmap = {a["name"]: a["id"] for a in c.execute("SELECT id, name FROM accounts").fetchall()}
    meta = None
    pending_ids={}
    with open(path,"rb") as source,tarfile.open(fileobj=source,mode="r|*") as archive,db.conn() as conn:
        accounts,keys=[],{}
        for member in archive:
            if member.name not in ("manifest.json","accounts.json","vault.bin"):
                break
            if member.size>16*1024**2:
                raise ValueError("Metadati troppo grandi")
            content=archive.extractfile(member).read()
            if member.name=="manifest.json" and json.loads(content).get("format")!=FORMAT:
                raise ValueError("Backup non valido")
            if member.name=="accounts.json":
                accounts=json.loads(content)
            if member.name=="vault.bin" and ctx.params.get("ticket"):
                accounts,keys=portable.unpack(content,decrypt(ctx.params["ticket"]))
        portable.restore(conn,accounts,keys,accmap)
    with open(path, "rb") as fh, tarfile.open(fileobj=fh, mode="r|*") as tar, db.conn() as c:
        for ti in tar:
            ctx.check_cancel()
            if not ti.isfile():
                continue
            if not ti.name.startswith("emails/") or not ti.name.endswith(".eml"):
                data = tar.extractfile(ti).read()
            if ti.name == "manifest.json":
                m = json.loads(data)
                if m.get("format") != FORMAT:
                    raise ValueError("file non riconosciuto come esportazione mailarchive")
                continue
            if ti.name.startswith("pending/") and ti.name.endswith(".json"):
                from . import pending
                pending.restore(c,ti.name,data,pending_ids,accmap)
                continue
            if ti.name.startswith("history/") and ti.name.endswith(".json"):
                for entry in json.loads(data):
                    if entry["status"] not in ("done","cancelled","error"):
                        continue
                    key=hashlib.sha256(_jdump(["native",entry])).hexdigest()
                    c.execute("""INSERT INTO jobs(type,status,progress,total,message,log,created_at,
                              started_at,finished_at,light_history_key)
                              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                              (entry["type"],entry["status"],entry["progress"],entry["total"],
                               entry["message"],entry["log"] or "",entry["created_at"],
                               entry["started_at"],entry["finished_at"],key))
                continue
            if ti.name=="smart.json":
                for item in json.loads(data):
                    if isinstance(item.get("criteria"),dict) and isinstance(item.get("name"),str):
                        c.execute("INSERT INTO smart_folders VALUES (%s,%s) ON CONFLICT DO NOTHING",
                                  (item["name"],json.dumps(item["criteria"])))
                continue
            if ti.name == "filters.json":
                from .filters import jsonb

                with c.transaction():
                    if not c.execute("SELECT 1 FROM filters LIMIT 1").fetchone():
                        for f in json.loads(data):
                            acts = []
                            active=bool(ctx.params.get("restore_filters") and f.get("enabled") is True)
                            for a in f.get("actions") or []:
                                a = {"type": a.get("type"), "params": dict(a.get("params") or {})}
                                if a["type"] == "del":
                                    aid = accmap.get(a["params"].pop("account", None))
                                    if not aid:
                                        active=False
                                        ctx.log(f"filtro {f['name']}: account IMAP non trovato, azione tolta")
                                        continue
                                    a["params"]["account_id"] = aid
                                acts.append(a)
                            if active:
                                from .filters import validate_actions
                                acts=validate_actions(acts,connection=c)
                            c.execute("""INSERT INTO filters(name, position, enabled, criteria, actions,
                                       matched_total,last_matched_at,created_at)
                                       VALUES (%s,%s,%s,%s,%s,%s,%s,coalesce(%s::timestamptz,now()))""",
                                      (f["name"], f.get("position", 0), active,
                                       jsonb(f.get("criteria") or {}), jsonb(acts),f.get("matched_total",0),
                                       f.get("last_matched_at"),f.get("created_at")))
                continue
            if ti.name == "folder_moves.json":
                with c.transaction():
                    for mv in json.loads(data):
                        c.execute("INSERT INTO folder_moves(src, dst) VALUES (%s, %s) ON CONFLICT (src) DO NOTHING",
                                  (mv["src"], mv["dst"]))
                continue
            if ti.name == "folders.json":
                with c.transaction():
                    for fp in json.loads(data):
                        c.execute("INSERT INTO folders(path) VALUES (%s) ON CONFLICT DO NOTHING", (fp,))
                continue
            if ti.name.endswith(".purged.json") and ti.name.startswith("emails/"):
                try:
                    with c.transaction(), c.cursor() as cur:
                        is_new = _import_purged(cur, json.loads(data), accmap)
                    new += is_new
                    dup += not is_new
                except Exception as e:  # noqa: BLE001
                    err += 1
                    ctx.log(f"ERRORE {ti.name}: {e}")
                continue
            if ti.name.endswith(".json") and ti.name.startswith("emails/"):
                meta = json.loads(data)
                continue
            if ti.name.endswith(".eml") and ti.name.startswith("emails/"):
                locs = []
                for l in (meta or {}).get("locations", []):
                    l = dict(l)
                    l["account_id"] = accmap.get(l.pop("account", None))
                    if not l["account_id"]:
                        l["folder"] = l["uid"] = l["uidvalidity"] = None
                    l["source_type"] = l.get("source_type") or "export"
                    locs.append(l)
                if not locs:
                    locs = [{"vfolder": "Importati", "source_type": "export", "source_path": path}]
                try:
                    with archive_message(tar.extractfile(ti),ti.size,ctx.check_cancel) as data:
                        if meta and meta.get("sha256") and sha256(data) != meta["sha256"]:
                            raise ValueError("hash non corrispondente")
                        with c.transaction(), c.cursor() as cur:
                            eid_new, is_new = store_message(
                                cur, data, locs, extracted=(meta or {}).get("parts"),
                                by_hash=True, flags={"seen": (meta or {}).get("seen"), "flagged": (meta or {}).get("flagged")},
                            )
                            from .store import restore_originals
                            restore_originals(cur,eid_new,(meta or {}).get("originals",[]))
                            if is_new:  # già filtrata nell'archivio di origine
                                cur.execute("UPDATE emails SET filters_applied = true WHERE id=%s", (eid_new,))
                    del data
                    new += is_new
                    dup += not is_new
                except Exception as e:  # noqa: BLE001
                    err += 1
                    ctx.log(f"ERRORE {ti.name}: {e}")
                meta = None
                if (new + dup + err) % 100 == 0:
                    c.commit()
                    ctx.update(progress=fh.tell(), message=f"nuove {new}, già presenti {dup}, errori {err}")
        c.commit()
    msg = f"nuove {new}, già presenti {dup}, errori {err}"
    return {"new": new, "duplicates": dup, "errors": err}, msg


def _import_purged(cur, m: dict, accmap: dict) -> bool:
    """Ricrea un'email del cestino locale (solo dati), così non verrà riscaricata."""
    from .store import add_locations

    row = cur.execute("SELECT id FROM emails WHERE raw_sha256=%s", (m["raw_sha256"],)).fetchone()
    if row:
        return False
    cols = ["raw_sha256", "raw_size", "seen", "flagged", "imported_at", "purged_at", "preview", "message_id",
            "msgid_norm", "date", "date_header", "subject", "from_addr", "to_addrs", "cc_addrs", "bcc_addrs",
            "reply_to", "in_reply_to", "references_hdr", "attachments", "attachment_count", "lang"]
    vals = [m.get(k) for k in cols]
    cur.execute(
        f"""INSERT INTO emails ({", ".join(cols)}, purged_headers, tsv)
            VALUES ({", ".join(["%s"] * len(cols))}, %s,
                    setweight(safe_tsv(%s), 'A') || setweight(safe_tsv(%s), 'B'))
            RETURNING id""",
        vals + [base64.b64decode(m.get("purged_headers_b64") or ""), m.get("subject") or "",
                " ".join(m.get(k) or "" for k in ("from_addr", "to_addrs", "cc_addrs", "bcc_addrs", "attachments"))],
    )
    eid = cur.fetchone()["id"]
    locs = []
    for l in m.get("locations", []):
        l = dict(l)
        l["account_id"] = accmap.get(l.pop("account", None))
        if not l["account_id"]:
            l["folder"] = l["uid"] = l["uidvalidity"] = None
        locs.append(l)
    from .store import restore_originals
    restore_originals(cur,eid,m.get("originals",[]))
    add_locations(cur, eid, locs)
    return True
