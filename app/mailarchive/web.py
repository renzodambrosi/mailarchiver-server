"""API web (FastAPI) e interfaccia statica."""
from __future__ import annotations

import html as htmlmod
import os
from datetime import datetime
import re
import secrets

from .public_url import PREFIX
from .diagnostics import install, tr, job
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .portable import ticket
from .dashboard import Dashboard
from .formats import FORMATS
from . import db, jobs, mime_store as ms, oauth
from .config import settings
from .imap_client import PROVIDERS, load_account, test_account
from .search import count as search_count
from .search import resolve_ids, search
from .store import PurgedError, load_raw, load_tree, part_content
from .util import encrypt

STATIC = os.path.join(os.path.dirname(__file__), "static")
_basic = HTTPBasic(auto_error=False)


def auth(creds: HTTPBasicCredentials | None = Depends(_basic)):
    if not settings.web_password:
        return
    ok = creds is not None and secrets.compare_digest(creds.username, settings.web_user or "admin") and \
        secrets.compare_digest(creds.password, settings.web_password)
    if not ok:
        raise HTTPException(401, "autenticazione richiesta", headers={"WWW-Authenticate": "Basic"})


app = FastAPI(title="Mail Archive", dependencies=[Depends(auth)])
install(app)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


# ----------------------------------------------------------------------
# Ricerca

class SearchReq(BaseModel):
    q_regex: bool = False
    q: str | None = None
    adv: list[dict] | None = None
    date_from: str | None = None
    date_to: str | None = None
    attachment_preview: bool = False
    group_threads: bool = False
    subset: list[int] | None = None
    same_attachment: bool = False
    has_attachments: bool | None = None
    vfolder: str | None = None
    trash: bool | None = None
    sort: str | None = "date"
    dir: str | None = "desc"
    page: int = 1
    size: int = 50


@app.post("/api/search")
def api_search(req: SearchReq, count: int = 1):
    """count=0: solo la pagina di risultati (veloce); il totale si chiede a /api/search/count."""
    try:
        return search(req.model_dump(), with_count=bool(count))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"ricerca non valida: {e}") from e


@app.post("/api/search/count")
def api_search_count(req: SearchReq):
    try:
        return {"total": search_count(req.model_dump())}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"ricerca non valida: {e}") from e


_dashboard = Dashboard()


@app.get("/api/stats")
def stats():
    return _dashboard.read(_stats, 10)


def _stats():
    with db.conn() as c:
        r = c.execute(
            """SELECT count(*) FILTER (WHERE purged_at IS NULL) AS emails,
                      count(*) FILTER (WHERE purged_at IS NOT NULL) AS trash,
                      coalesce(sum(raw_size) FILTER (WHERE purged_at IS NULL),0) AS raw_bytes,
                      (SELECT count(*) FROM mime_parts WHERE extract_status='pending') AS pending,
                      (SELECT count(*) FROM mime_parts WHERE extract_status='running') AS running,
                      (SELECT count(*) FROM mime_parts WHERE extract_status='error') AS errors,
                      pg_database_size(current_database()) AS db_bytes FROM emails"""
        ).fetchone()
    return r


_index_cache: dict = {"at": 0.0, "data": None}


def _index_progress() -> dict:
    """Avanzamento dell'indicizzazione. I conteggi completi (scansione della tabella) sono tenuti in cache 10 s."""
    import time as _t

    now = _t.monotonic()
    with db.conn() as c:
        if _index_cache["data"] is None or now - _index_cache["at"] > 10:
            rows = c.execute(
                """SELECT extract_status AS st, count(*) AS n, count(*) FILTER (WHERE ocr) AS ocr,
                     count(*) FILTER (WHERE extract_status IN ('done','skipped','error')
                       AND extract_method IS DISTINCT FROM 'body' AND coalesce(btrim(text_content),'')='') AS empty
                   FROM mime_parts WHERE kind='leaf' AND extract_status <> 'none' GROUP BY 1"""
            ).fetchall()
            _index_cache["data"] = {r["st"]: r for r in rows}
            _index_cache["at"] = _t.monotonic()
        by = _index_cache["data"]
        # questi sono economici (indici parziali): sempre aggiornati
        pending = c.execute("SELECT count(*) AS n FROM mime_parts WHERE extract_status='pending'").fetchone()["n"]
        running = c.execute("SELECT count(*) AS n FROM mime_parts WHERE extract_status='running'").fetchone()["n"]
        last5 = c.execute(
            "SELECT count(*) AS n FROM mime_parts WHERE extracted_at > now() - interval '5 minutes'").fetchone()["n"]
        current = c.execute(
            """SELECT p.filename, p.content_type, p.size, e.subject FROM mime_parts p JOIN emails e ON e.id=p.email_id
               WHERE p.extract_status='running' ORDER BY p.id LIMIT 10""").fetchall()
    g = lambda k: by.get(k, {}).get("n", 0)  # noqa: E731
    done, skipped, errors = g("done"), g("skipped"), g("error")
    finished = done + skipped + errors
    total = finished + pending + running
    rate = last5 / 5.0  # parti al minuto
    return {
        "total": total, "finished": finished, "done": done, "skipped": skipped, "errors": errors,
        "pending": pending, "running": running,
        "ocr": sum(r.get("ocr", 0) for r in by.values()),
        "empty":sum(r["empty"] for r in by.values()),
        "percent": round(100.0 * finished / total, 1) if total else 100.0,
        "rate_per_min": round(rate, 1),
        "eta_minutes": round((pending + running) / rate) if rate > 0 and pending + running else None,
        "current": current,
    }


@app.get("/api/index/progress")
def index_progress():
    return _dashboard.read(_index_progress, 3)


def _error_category(msg: str) -> str:
    m = (msg or "").lower()
    if any(k in m for k in ("password", "encrypt", "protected", "cifrat")):
        return "Protetto da password o cifrato"
    if any(k in m for k in ("timeout", "timed out", "tempo")):
        return "Tempo scaduto (file troppo grande o complesso)"
    if any(k in m for k in ("unsupported", "415", "not supported", "no parser")):
        return "Formato non supportato"
    if any(k in m for k in ("connect", "connection", "refused", "502", "503", "resolve")):
        return "Servizio di estrazione (Tika) non raggiungibile"
    if any(k in m for k in ("memory", "killed", "oom")):
        return "Memoria insufficiente"
    return "File danneggiato o non leggibile"


@app.get("/api/index/errors")
def index_errors(limit: int = 500):
    with db.conn() as c:
        rows = c.execute(
            """SELECT p.id, p.email_id, p.path, p.filename, p.content_type, p.size, p.extract_error,
                      e.subject, e.from_addr, e.date
               FROM mime_parts p JOIN emails e ON e.id = p.email_id
               WHERE p.extract_status='error' ORDER BY p.id DESC LIMIT %s""", (min(max(limit, 1), 5000),)
        ).fetchall()
    for r in rows:
        r["category"] = tr(_error_category(r["extract_error"]))
        r["extract_error"] = tr(r["extract_error"])
    return rows


@app.get("/api/folders")
def folders():
    """Cartelle virtuali con il numero di email (escluse quelle nel cestino locale)."""
    with db.conn() as c:
        rows = c.execute(
            """SELECT l.vfolder, count(DISTINCT l.email_id) AS n FROM email_locations l
               JOIN emails e ON e.id = l.email_id AND e.purged_at IS NULL
               WHERE NOT l.hidden
               GROUP BY l.vfolder ORDER BY l.vfolder"""
        ).fetchall()
        have = {r["vfolder"] for r in rows}
        rows += [{"vfolder": r["path"], "n": 0} for r in c.execute("SELECT path FROM folders").fetchall()
                 if r["path"] not in have]
        rows.sort(key=lambda r: r["vfolder"].lower())
        trash = c.execute("SELECT count(*) AS n FROM emails WHERE purged_at IS NOT NULL").fetchone()["n"]
        total = c.execute("SELECT count(*) AS n FROM emails WHERE purged_at IS NULL").fetchone()["n"]
    return {"folders": rows, "trash": trash, "total": total}


# ----------------------------------------------------------------------
# Dettaglio email

def _headers_list(node: ms.Node):
    out = []
    for k, v in node.hdr.items():
        out.append({"name": k, "value": ms.hdecode(v)})
    return out


@app.get("/api/emails/{eid}")
def email_detail(eid: int):
    with db.conn() as c, c.cursor() as cur:
        e = cur.execute(
            """SELECT id, message_id, to_char(date AT TIME ZONE %s, 'YYYY-MM-DD HH24:MI:SS') AS date, subject,
                      from_addr, to_addrs, cc_addrs, bcc_addrs, reply_to, attachments, raw_size, raw_sha256,
                      lang, seen, flagged, imported_at, body_text, purged_at, purged_headers, preview
               FROM emails WHERE id=%s""",
            (settings.tz, eid),
        ).fetchone()
        if not e:
            raise HTTPException(404)
        parts = cur.execute(
            """SELECT id, path, kind, content_type, filename, disposition, content_id, size, is_attachment,
                      extract_status, extract_method, extract_error, text_lang, ocr,
                      left(text_content, 200000) AS text
               FROM mime_parts WHERE email_id=%s ORDER BY id""",
            (eid,),
        ).fetchall()
        locs = cur.execute(
            """SELECT l.vfolder, l.source_type, l.source_path, a.name AS account, l.folder, l.uid,
                      l.remote_deleted_at, l.hidden
               FROM email_locations l LEFT JOIN accounts a ON a.id=l.account_id WHERE email_id=%s ORDER BY l.id""",
            (eid,),
        ).fetchall()
        root = load_tree(cur, eid,"view")
        if not e["seen"]:
            cur.execute("UPDATE emails SET seen=true WHERE id=%s", (eid,))
            c.commit()
    if root is not None:
        e["headers"] = _headers_list(root)
    elif e["purged_headers"]:
        e["headers"] = [{"name": k, "value": ms.hdecode(v)}
                        for k, v in ms.parse_headers(bytes(e["purged_headers"])).items()]
    else:
        e["headers"] = []
    e.pop("purged_headers", None)
    e["purged"] = e["purged_at"] is not None
    for part in parts:
        part["extract_error"] = tr(part["extract_error"])
    e["parts"] = parts
    e["locations"] = locs
    return e


def _cid_map(root: ms.Node, eid: int) -> dict[str, str]:
    m = {}
    for n in root.walk():
        if n.kind == "leaf":
            url = f"{PREFIX}/api/emails/{eid}/parts/{n.path}?inline=1"
            if n.content_id:
                m["cid:" + n.content_id] = url
            loc = n.hdr.get("Content-Location") if n.hdr else None
            if loc:
                m[str(loc).strip()] = url
    return m


@app.get("/api/emails/{eid}/html", response_class=HTMLResponse)
def email_html(eid: int, remote: int = 0):
    from .store import body_nodes

    with db.conn() as c, c.cursor() as cur:
        root = load_tree(cur, eid,"view")
        purged = cur.execute("SELECT preview FROM emails WHERE id=%s AND purged_at IS NOT NULL",
                             (eid,)).fetchone() if root is None else None
    if root is None and purged is not None:
        return HTMLResponse(
            '<meta charset="utf-8"><div style="font-family:system-ui,sans-serif;color:#555;padding:16px">'
            f'<p><b>{tr("Email nel cestino locale.")}</b> '
            f'{tr("Allegati e contenuto sono stati eliminati per liberare spazio. Restano i dati per riconoscerla e per non riscaricarla dal server.")}</p>'
            f'<p style="color:#888">{tr("Anteprima")}: {htmlmod.escape(purged["preview"] or "")}…</p></div>',
            headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
    if root is None:
        raise HTTPException(404)
    plain, html = body_nodes(root)
    if html is not None:
        body = ms.text_of(html)
        cmap = _cid_map(root, eid)

        def repl(m):
            key = m.group(2)
            return m.group(1) + cmap.get(key, cmap.get(key.replace("cid:", "cid:<", 1) + ">", key))

        body = re.sub(r'((?:src|background)\s*=\s*["\']?)(cid:[^"\'\s>]+)', repl, body, flags=re.I)
        if "<meta charset" not in body.lower():
            body = '<meta charset="utf-8">' + body
    elif plain is not None:
        txt = htmlmod.escape(ms.text_of(plain))
        txt = re.sub(r"(https?://[^\s<]+)", r'<a href="\1" target="_blank" rel="noopener">\1</a>', txt)
        body = ('<meta charset="utf-8"><pre style="white-space:pre-wrap;font-family:system-ui,sans-serif;'
                f'font-size:14px">{txt}</pre>')
    else:
        body = '<meta charset="utf-8"><p style="font-family:sans-serif;color:#888">(nessun corpo testuale)</p>'
    img = "* data: blob:" if remote else "'self' data:"
    csp = f"default-src 'none'; img-src {img}; style-src 'unsafe-inline' {'*' if remote else ''}; " \
          "font-src data:; base-uri 'none'; form-action 'none'"
    return HTMLResponse(body, headers={"Content-Security-Policy": csp, "X-Content-Type-Options": "nosniff"})


def stream_email(eid,source=False):
    from fastapi.responses import StreamingResponse
    from .store import iter_raw
    with db.conn() as c:
        row=c.execute("SELECT subject,purged_at,raw_size FROM emails WHERE id=%s",(eid,)).fetchone()
        if not row:
            raise HTTPException(404)
        if row["purged_at"]:
            raise PurgedError("Email nel cestino locale")
    def blocks():
        with db.conn() as c,c.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            yield from iter_raw(cur,eid)
    headers={"X-Content-Type-Options":"nosniff","Content-Length":str(row["raw_size"])}
    if not source:
        name=re.sub(r"[^a-zA-Z0-9._ -]+","_",row["subject"] or "email")[:80].strip() or "email"
        headers["Content-Disposition"]=f'attachment; filename="{eid}-{name}.eml"'
    return StreamingResponse(blocks(),media_type="text/plain" if source else "message/rfc822",headers=headers)


@app.get("/api/emails/{eid}/eml")
def email_eml(eid:int):
    return stream_email(eid)


@app.get("/api/emails/{eid}/source")
def email_source(eid:int):
    return stream_email(eid,True)


@app.get("/api/emails/{eid}/parts/{path}/preview")
def preview_attachment(eid:int,path:str,page:int=1):
    if path=="root": path=""
    import httpx
    import mimetypes
    from .preview import MAX,OFFICE
    with db.conn() as c,c.cursor() as cur:
        row=cur.execute("SELECT size,content_type,filename FROM mime_parts WHERE email_id=%s AND path=%s AND kind='leaf'",
                        (eid,path)).fetchone()
        if not row:
            raise HTTPException(404)
        if (row["size"] or 0)>MAX:
            raise HTTPException(413)
        ext=os.path.splitext(row["filename"] or "")[1].lower().lstrip(".")
        if ext not in OFFICE|{"pdf"}:
            ext=(mimetypes.guess_extension(row["content_type"] or "") or "").lstrip(".")
        if ext not in OFFICE|{"pdf"}:
            raise HTTPException(415)
        _,data=part_content(cur,eid,path)
    try:
        with httpx.Client(transport=httpx.HTTPTransport(uds="/renderer/render.sock"),timeout=90) as client:
            response=client.post(f"http://renderer/page/{ext}/{page}",content=data)
            response.raise_for_status()
    except httpx.HTTPError:
        raise HTTPException(422) from None
    return Response(response.content,media_type="image/jpeg",headers={
        "X-Pages":response.headers["X-Pages"],"Cache-Control":"private, no-store",
        "X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'"})


@app.get("/api/emails/{eid}/parts/{path}")
def email_part(eid: int, path: str, inline: int = 0):
    if path=="root": path=""
    from .store import attachment_blocks
    from fastapi.responses import StreamingResponse
    with db.conn() as c, c.cursor() as cur:
        meta=cur.execute("""SELECT content_type, filename, charset, cte, enc_params FROM mime_parts
            WHERE email_id=%s AND path=%s""",(eid,path)).fetchone()
        if not meta:
            raise HTTPException(404)
        chunks=(meta["enc_params"] or {}).get("chunks")
        if chunks:
            def stream():
                with db.conn() as conn,conn.cursor() as reader:
                    reader.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    yield from attachment_blocks(reader,eid,path,chunks,meta["cte"])
            response,data=StreamingResponse,stream()
        else:
            response=Response
            meta,data=part_content(cur,eid,path)
    ct = meta["content_type"] or "application/octet-stream"
    fn = meta["filename"] or f"parte-{path}"
    safe_inline = inline and (ct.startswith("image/") and ct != "image/svg+xml" or ct in ("application/pdf", "text/plain"))
    if ct.startswith("text/") and meta.get("charset"):
        ct += f"; charset={meta['charset']}"
    from urllib.parse import quote

    disp = "inline" if safe_inline else "attachment"
    return response(data, media_type=ct if safe_inline else "application/octet-stream", headers={
        "Content-Disposition": f"{disp}; filename*=UTF-8''{quote(fn)}",
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; img-src 'self'",
    })


class FlagReq(BaseModel):
    ids: list[int]
    seen: bool | None = None
    flagged: bool | None = None


@app.post("/api/emails/flags")
def set_flags(req: FlagReq):
    with db.conn() as c:
        if req.seen is not None:
            c.execute("UPDATE emails SET seen=%s WHERE id = ANY(%s)", (req.seen, req.ids))
        if req.flagged is not None:
            c.execute("UPDATE emails SET flagged=%s WHERE id = ANY(%s)", (req.flagged, req.ids))
        c.commit()
    return {"ok": True}


# ----------------------------------------------------------------------
# Import da percorsi configurati nel .env

def _resolve_import_path(root_id: str, rel: str) -> str:
    root = next((r for r in settings.import_roots if r["id"] == root_id), None)
    if root is None:
        raise HTTPException(404, "cartella di import non configurata")
    base = os.path.realpath(root["path"])
    p = os.path.realpath(os.path.join(base, rel.lstrip("/")))
    if p != base and not p.startswith(base + os.sep):
        raise HTTPException(400, "percorso non valido")
    return p


@app.get("/api/import/roots")
def import_roots():
    return [{"id": r["id"], "label": r["label"]} for r in settings.import_roots]


from .import_files import RemoveFile, fingerprint, remove


@app.delete("/api/import/file")
def delete_import_file(req: RemoveFile):
    return remove(req)


@app.get("/api/import/browse")
def import_browse(root: str, path: str = ""):
    p = _resolve_import_path(root, path)
    if not os.path.isdir(p):
        raise HTTPException(400, "non è una cartella")
    out = []
    with os.scandir(p) as it:
        for d in it:
            try:
                if d.is_symlink():
                    continue
                st = d.stat(follow_symlinks=False)
                out.append({"token":fingerprint(st) if root=="1" else None,"name": d.name, "dir": d.is_dir(), "size": st.st_size if d.is_file() else None})
            except OSError:
                continue
    out.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    return {"path": path.strip("/"), "entries": out}


class ImportReq(BaseModel):
    cache_stream: bool=False
    gmail_account_id: int | None = None
    takeout_date: str = ""
    takeout_complete: bool = False
    backup_password: str=""
    restore_filters: bool=False
    root: str
    path: str = ""
    vfolder: str | None = None


@app.post("/api/import/path")
def import_from_path(req: ImportReq):
    p = _resolve_import_path(req.root, req.path)
    if not os.path.exists(p):
        raise HTTPException(404, "percorso inesistente")
    label = next(r["label"] for r in settings.import_roots if r["id"] == req.root)
    base = os.path.basename(req.path.strip("/")) if req.path.strip("/") else os.path.basename(label.rstrip("/"))
    explicit = bool(req.vfolder and req.vfolder.strip())
    if explicit:
        from .archive import norm_folder

        try:
            vf = norm_folder(req.vfolder)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
    else:
        vf = f"Import/{base or 'file'}"
    backup = p.lower().endswith((".tar", ".tar.gz", ".tgz")) and _is_export(p)
    extra = {}
    if req.gmail_account_id is not None:
        from . import takeout
        try:
            if not req.takeout_complete or req.gmail_account_id <= 0 or backup or p.lower().endswith(".sqlite"):
                raise ValueError
            extra = dict(gmail_account_id=req.gmail_account_id, takeout_start=takeout.start(req.takeout_date))
        except ValueError:
            raise HTTPException(400,"Parametri non validi")
    if backup:
        jid = jobs.enqueue("import_archive", {"restore_filters":req.restore_filters,"ticket":ticket(req.backup_password),"path": p, "display": f"{label}/{req.path}"})
    else:
        jid = jobs.enqueue("import_path", {**extra,"cache_stream":req.cache_stream,"path": p, "vfolder": vf, "explicit_vfolder": explicit,
                                           "display": f"{label}/{req.path}"})
    return {"job_id": jid}


def _is_export(p: str) -> bool:
    import tarfile

    try:
        with tarfile.open(p, "r|*") as t:
            first = t.next()
            return first is not None and first.name == "manifest.json"
    except Exception:  # noqa: BLE001
        return False


# ----------------------------------------------------------------------
# Account IMAP

from . import connections
app.include_router(connections.router)
from . import existing_takeout
app.include_router(existing_takeout.router)

class AccountReq(BaseModel):
    security: str|None=None
    p12: str|None=None
    name: str
    provider: str = "generic"
    host: str | None = None
    port: int | None = None
    use_ssl: bool = True
    tls_verify: bool = True
    username: str
    auth_type: str = "password"
    password: str | None = None
    folders_exclude: str = ""
    enabled: bool = True


def _public_acc(a):
    keys = ("retention_scope","auto_filters","sync_minutes","sync_days","retention_mode","retention_days","id", "name", "provider", "host", "port", "use_ssl", "tls_verify", "username", "auth_type", "folders_exclude",
            "enabled", "last_sync_at", "last_error", "created_at")
    d = {k: a[k] for k in keys}
    d["takeout_cursor_at"] = a.get("sync_cursor") if a.get("takeout_at") else None
    d["last_error"] = tr(d["last_error"])
    d["security"]="none" if a["plain_imap"] else "tls" if a["use_ssl"] else "starttls"
    d["has_password"] = bool(a.get("secret_enc"))
    d["authorized"] = bool(a.get("oauth_enc"))
    return d


@app.get("/api/accounts")
def accounts():
    with db.conn() as c:
        return [_public_acc(a) for a in c.execute("SELECT * FROM accounts ORDER BY name").fetchall()]


def _acc_values(req: AccountReq):
    prov = PROVIDERS.get(req.provider, {})
    host = req.host or prov.get("host")
    if not host:
        raise HTTPException(400, "host obbligatorio")
    auth_type = "oauth2_ms" if req.provider == "office365" and req.auth_type == "oauth2_ms" else req.auth_type
    return host, req.port or prov.get("port", 993), auth_type


@app.post("/api/accounts")
def create_account(req: AccountReq):
    plain=connections.validate(req)=="none"
    host, port, auth_type = _acc_values(req)
    if req.auth_type=="external" and not req.p12:
        raise HTTPException(400,"Fornisci il certificato client")
    with db.conn() as c:
        row = c.execute(
            """INSERT INTO accounts(name, provider, host, port, use_ssl, tls_verify, username, auth_type, secret_enc,
                 folders_exclude, enabled,plain_imap) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (req.name, req.provider, host, port, req.use_ssl, req.tls_verify, req.username, auth_type,
             encrypt({"password":req.password,"p12":req.p12}) if req.password or req.p12 else None, req.folders_exclude, req.enabled,plain),
        ).fetchone()
        c.commit()
    return _public_acc(row)


@app.put("/api/accounts/{aid}")
def update_account(aid: int, req: AccountReq):
    plain=connections.validate(req)=="none"
    host, port, auth_type = _acc_values(req)
    with db.conn() as c:
        old=c.execute("SELECT * FROM accounts WHERE id=%s FOR UPDATE",(aid,)).fetchone()
        if not old:
            raise HTTPException(404)
        from .util import decrypt
        changed=(host,port,req.username,auth_type,req.use_ssl,plain,req.tls_verify)!=tuple(old[k] for k in
            ("host","port","username","auth_type","use_ssl","plain_imap","tls_verify"))
        if (host,req.username,req.provider)!=(old["host"],old["username"],old["provider"]):
            c.execute("UPDATE accounts SET takeout_at=NULL,sync_cursor=NULL,last_sync_at=NULL WHERE id=%s",(aid,))
            c.execute("DELETE FROM account_folders WHERE account_id=%s",(aid,))
        secret={} if changed else decrypt(old["secret_enc"]) or {}
        if req.password:
            secret["password"]=req.password
        if req.p12:
            secret["p12"]=req.p12
        if auth_type=="external" and not secret.get("p12"):
            raise HTTPException(400,"Fornisci il certificato client")
        if changed and auth_type in ("scram","password") and not req.password:
            raise HTTPException(400,"Connessione modificata. Reinserisci la password")
        c.execute("""UPDATE accounts SET name=%s,provider=%s,host=%s,port=%s,use_ssl=%s,tls_verify=%s,username=%s,
            auth_type=%s,folders_exclude=%s,enabled=%s,plain_imap=%s,secret_enc=%s,last_check_at=CASE WHEN NOT enabled THEN now() ELSE last_check_at END,
            oauth_enc=CASE WHEN %s THEN NULL ELSE oauth_enc END WHERE id=%s""",
            (req.name,req.provider,host,port,req.use_ssl,req.tls_verify,req.username,auth_type,req.folders_exclude,
             req.enabled,plain,encrypt(secret) if secret else None,changed,aid))
        c.commit()
    return {"ok": True}


@app.delete("/api/accounts/{aid}")
def delete_account(aid: int):
    """Rimuove la configurazione dell'account. Le email archiviate restano."""
    with db.conn() as c:
        c.execute("DELETE FROM accounts WHERE id=%s", (aid,))
        c.commit()
    return {"ok": True}


@app.post("/api/accounts/{aid}/test")
def account_test(aid: int):
    try:
        return {"ok": True, "folders": test_account(load_account(aid))}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": tr(str(e))}


class SyncReq(BaseModel):
    reconcile: bool=False
    full: bool=False
    date_from: str | None = None  # 'YYYY-MM-DDTHH:MM', ora locale (TZ)
    date_to: str | None = None


@app.post("/api/accounts/{aid}/sync")
def account_sync(aid: int, req: SyncReq | None = None):
    params: dict = {"account_id": aid}
    if req:
        if req.reconcile:
            params["reconcile"]=True
        if req.full:
            params["full"]=True
        for k in ("date_from", "date_to"):
            v = getattr(req, k)
            if v:
                try:
                    datetime.fromisoformat(v.replace("Z", "+00:00"))
                except ValueError as e:
                    raise HTTPException(400, f"data non valida: {v}") from e
                params[k] = v
    with db.conn() as c:
        jid=jobs.enqueue_sync(c,params)
        if jid is None:
            raise HTTPException(409,"Sincronizzazione già in corso per questo account")
        return {"job_id":jid}


def _save_tokens(aid: int, tok: dict):
    with db.conn() as c:
        c.execute("UPDATE accounts SET oauth_enc=%s, auth_type='oauth2_ms', last_error=NULL WHERE id=%s",
                  (encrypt(tok), aid))
        c.commit()


@app.post("/api/accounts/{aid}/oauth/authorize")
def oauth_authorize(aid: int):
    """Flusso con redirect sul browser (authorization code + PKCE)."""
    with db.conn() as c:
        acc = c.execute("SELECT username FROM accounts WHERE id=%s", (aid,)).fetchone()
    if not acc:
        raise HTTPException(404)
    try:
        return oauth.start_browser_flow(aid, acc["username"])
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)) from e


def _oauth_page(ok: bool, msg: str) -> HTMLResponse:
    color = "#2e9a52" if ok else "#c0392b"
    body = (f'<!DOCTYPE html><meta charset="utf-8"><title>Mail Archive</title>'
            f'<body style="font-family:system-ui,sans-serif;padding:40px;max-width:640px">'
            f'<h2 style="color:{color}">{tr("Autorizzazione completata" if ok else "Autorizzazione non riuscita")}</h2>'
            f'<p>{htmlmod.escape(tr(msg))}</p><p>{tr("Puoi chiudere questa scheda e tornare a Mail Archive.")}</p>'
            f'<script>setTimeout(()=>window.close(),{3000 if ok else 600000})</script></body>')
    return HTMLResponse(body, status_code=200 if ok else 400)


@app.get("/api/oauth/ms/callback", response_class=HTMLResponse)
def oauth_callback(state: str = "", code: str | None = None, error: str | None = None,
                   error_description: str | None = None):
    try:
        aid, tok = oauth.finish_browser_flow(state, code, error_description or error)
    except Exception as e:  # noqa: BLE001
        return _oauth_page(False, str(e))
    _save_tokens(aid, tok)
    return _oauth_page(True, "L'account Microsoft è collegato: ora puoi sincronizzarlo.")


@app.get("/api/oauth/ms/status")
def oauth_status(state: str):
    status = oauth.pending_status(state)
    status["error"] = tr(status["error"])
    return status


class OAuthPaste(BaseModel):
    url: str


@app.post("/api/oauth/ms/complete")
def oauth_complete(req: OAuthPaste):
    """Riserva: l'utente incolla l'indirizzo della pagina di redirect (utile se il browser
    non è sulla stessa macchina dell'archivio e localhost non è raggiungibile)."""
    state, code, err = oauth.parse_redirect_url(req.url)
    if not state:
        raise HTTPException(400, "nell'indirizzo incollato non trovo il parametro state")
    try:
        aid, tok = oauth.finish_browser_flow(state, code, err)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)) from e
    _save_tokens(aid, tok)
    return {"done": True}


@app.post("/api/accounts/{aid}/oauth/start")
def oauth_start(aid: int):
    try:
        d = oauth.start_device_flow()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)) from e
    return {"user_code": d["user_code"], "verification_uri": d["verification_uri"],
            "device_code": d["device_code"], "interval": d.get("interval", 5), "message": d.get("message")}


class OAuthPoll(BaseModel):
    device_code: str


@app.post("/api/accounts/{aid}/oauth/poll")
def oauth_poll(aid: int, req: OAuthPoll):
    try:
        tok = oauth.poll_device_flow(req.device_code)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e)) from e
    if tok is None:
        return {"done": False}
    _save_tokens(aid, tok)
    return {"done": True}


class DeleteReq(BaseModel):
    email_ids: list[int] | None = None
    search: dict | None = None
    date_from: str | None = None
    date_to: str | None = None
    mode: str = "trash"  # trash | permanent
    dry_run: bool = True
    delete_local: bool = False  # elimina per sempre anche dall'archivio locale


@app.post("/api/accounts/{aid}/delete")
def account_delete(aid: int, req: DeleteReq):
    if not (req.email_ids or req.search or req.date_from or req.date_to):
        raise HTTPException(400, "specificare email selezionate, una ricerca o un intervallo di date")
    if req.mode not in ("trash", "permanent"):
        raise HTTPException(400, "modalità non valida")
    params = req.model_dump()
    params["account_id"] = aid
    if req.search:
        params["selection_count"] = search_count(req.search)
    return {"job_id": jobs.enqueue("imap_delete", params)}


# ----------------------------------------------------------------------
# Eliminazione dall'archivio locale

class ArchiveDeleteReq(BaseModel):
    email_ids: list[int] | None = None
    search: dict | None = None
    mode: str | None = None  # purge (solo dati, cestino locale) | full (completa)


@app.post("/api/archive/count")
def archive_count(req: ArchiveDeleteReq):
    if req.email_ids:
        return {"count": len(req.email_ids)}
    if req.search is not None:
        return {"count": search_count(req.search)}
    return {"count": 0}


@app.post("/api/archive/delete")
def archive_delete(req: ArchiveDeleteReq):
    if req.mode not in ("purge", "full"):
        raise HTTPException(400, "modalità non valida")
    if not req.email_ids and req.search is None:
        raise HTTPException(400, "nessuna email selezionata")
    return {"job_id": jobs.enqueue("archive_delete", req.model_dump())}


class FolderReq(BaseModel):
    path: str


@app.post("/api/folders")
def folder_create(req: FolderReq):
    from .archive import norm_folder

    try:
        path = norm_folder(req.path)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    with db.conn() as c:
        c.execute("INSERT INTO folders(path) VALUES (%s) ON CONFLICT DO NOTHING", (path,))
        c.commit()
    return {"path": path}


@app.delete("/api/folders")
def folder_delete(path: str):
    """Elimina una cartella vuota (e le sue sottocartelle vuote)."""
    like = path.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
    with db.conn() as c:
        n = c.execute(
            """SELECT count(*) AS n FROM email_locations l JOIN emails e ON e.id=l.email_id AND e.purged_at IS NULL
               WHERE NOT l.hidden AND (l.vfolder = %s OR l.vfolder LIKE %s)""", (path, like)).fetchone()["n"]
        if n:
            raise HTTPException(409, f"la cartella contiene {n} email: si possono eliminare solo cartelle vuote")
        r = c.execute("DELETE FROM folders WHERE path = %s OR path LIKE %s RETURNING path", (path, like)).fetchall()
        c.commit()
    return {"deleted": [x["path"] for x in r]}


# ----------------------------------------------------------------------
# Filtri

def _filter_out(f: dict, accnames: dict) -> dict:
    from .filters import LABELS, action_detail, describe, is_terminal

    acts = [{**a, "label": tr(LABELS.get(a["type"], a["type"])), "detail": action_detail(a, accnames)}
            for a in f["actions"] or []]
    return {**f, "summary": describe(f["criteria"] or {}), "actions": acts,
            "can_add": not (acts and is_terminal(acts[-1]))}


@app.get("/api/filters")
def filters_list():
    with db.conn() as c:
        rows = c.execute("SELECT * FROM filters ORDER BY position, id").fetchall()
        accnames = {a["id"]: a["name"] for a in c.execute("SELECT id, name FROM accounts").fetchall()}
        pending = c.execute("SELECT count(*) AS n FROM emails WHERE NOT filters_applied").fetchone()["n"]
    return {"filters": [_filter_out(f, accnames) for f in rows], "pending": pending}


class FilterCreate(BaseModel):
    name: str
    criteria: dict


@app.post("/api/filters")
def filter_create(req: FilterCreate):
    from .filters import clean_criteria, jsonb

    name = req.name.strip()
    if not name:
        raise HTTPException(400, "nome mancante")
    crit = clean_criteria(req.criteria)
    try:
        search_count(crit)  # criteri validi?
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"ricerca non valida: {e}") from e
    with db.conn() as c:
        row = c.execute(
            """INSERT INTO filters(name, position, criteria)
               VALUES (%s, (SELECT coalesce(max(position), 0) + 1 FROM filters), %s) RETURNING id""",
            (name, jsonb(crit))).fetchone()
        c.commit()
    return {"id": row["id"]}


class FilterUpdate(BaseModel):
    name: str | None = None
    enabled: bool | None = None


@app.put("/api/filters/{fid}")
def filter_update(fid: int, req: FilterUpdate):
    sets, args = [], []
    if req.name is not None:
        if not req.name.strip():
            raise HTTPException(400, "nome mancante")
        sets.append("name=%s")
        args.append(req.name.strip())
    if req.enabled is not None:
        sets.append("enabled=%s")
        args.append(req.enabled)
    if not sets:
        return {"ok": True}
    with db.conn() as c:
        if not c.execute(f"UPDATE filters SET {', '.join(sets)} WHERE id=%s RETURNING id", (*args, fid)).fetchone():
            raise HTTPException(404)
        c.commit()
    return {"ok": True}


def _set_actions(fid: int, change):
    from .filters import jsonb, validate_actions

    with db.conn() as c:
        f = c.execute("SELECT actions FROM filters WHERE id=%s FOR UPDATE", (fid,)).fetchone()
        if not f:
            raise HTTPException(404)
        acts = list(f["actions"] or [])
        change(acts)
        try:
            acts = validate_actions(acts)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        c.execute("UPDATE filters SET actions=%s WHERE id=%s", (jsonb(acts), fid))
        c.commit()
    return {"ok": True}


class ActionReq(BaseModel):
    type: str
    params: dict = {}


@app.post("/api/filters/{fid}/actions")
def filter_action_add(fid: int, req: ActionReq):
    return _set_actions(fid, lambda acts: acts.append({"type": req.type, "params": req.params}))


@app.delete("/api/filters/{fid}/actions/{idx}")
def filter_action_remove(fid: int, idx: int):
    def rm(acts):
        if not 0 <= idx < len(acts):
            raise HTTPException(404)
        acts.pop(idx)
    return _set_actions(fid, rm)


@app.post("/api/filters/{fid}/apply")
def filter_apply(fid: int):
    with db.conn() as c:
        f = c.execute("SELECT * FROM filters WHERE id=%s", (fid,)).fetchone()
    if not f:
        raise HTTPException(404)
    if not f["actions"]:
        raise HTTPException(400, "il filtro non ha azioni da applicare")
    jid = jobs.enqueue("filter_run", {"filter": f["name"], "filter_id": f["id"], "criteria": f["criteria"],
                                      "actions": f["actions"], "apply_now": True})
    return {"job_id": jid}


class FilterMove(BaseModel):
    dir: str  # up | down


@app.post("/api/filters/{fid}/move")
def filter_move(fid: int, req: FilterMove):
    with db.conn() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM filters ORDER BY position, id").fetchall()]
        if fid not in ids:
            raise HTTPException(404)
        i = ids.index(fid)
        j = i - 1 if req.dir == "up" else i + 1
        if 0 <= j < len(ids):
            ids[i], ids[j] = ids[j], ids[i]
            for pos, x in enumerate(ids, 1):
                c.execute("UPDATE filters SET position=%s WHERE id=%s", (pos, x))
            c.commit()
    return {"ok": True}


@app.delete("/api/filters/{fid}")
def filter_delete(fid: int):
    with db.conn() as c:
        c.execute("DELETE FROM filters WHERE id=%s", (fid,))
        c.commit()
    return {"ok": True}


# ----------------------------------------------------------------------
# Server IMAP di deposito: acceso/spento

class Automation(BaseModel):
    retention_scope: str="automatic"
    auto_filters: bool=False
    sync_minutes: int
    sync_days: int
    retention_days: int
    retention_mode: str


@app.post("/api/accounts/{aid}/automation")
def automate(aid:int, req:Automation):
    if (not 0<=req.sync_minutes<=525600 or req.sync_days not in (-1,0,1,7,30) or req.retention_scope not in ("manual","automatic","all")
        or not 0<=req.retention_days<=36500 or req.retention_mode not in ("permanent","trash")):
        raise HTTPException(400,"Parametri non validi")
    with db.conn() as c:
        if not c.execute("""UPDATE accounts SET retention_scope=%s,auto_filters=%s,sync_minutes=%s,sync_days=%s,retention_days=%s,
                retention_mode=%s,last_check_at=now() WHERE id=%s RETURNING id""",
                (req.retention_scope,req.auto_filters,req.sync_minutes,req.sync_days,req.retention_days,req.retention_mode,aid)).fetchone():
            raise HTTPException(404)
        c.commit()
    return {"ok":True}


class MoveReq(BaseModel):
    src: str
    dst: str


@app.post("/api/folders/move")
def folder_move(req: MoveReq):
    from .archive import norm_folder

    try:
        src, dst = norm_folder(req.src), norm_folder(req.dst)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if dst == src or dst.startswith(src + "/"):
        raise HTTPException(400, "non si può spostare una cartella dentro sé stessa")
    return {"job_id": jobs.enqueue("move_folder", {"src": src, "dst": dst})}


class AssignReq(BaseModel):
    email_ids: list[int] | None = None
    search: dict | None = None
    folder: str
    exclusive: bool = False


@app.post("/api/folders/assign")
def folder_assign(req: AssignReq):
    from .archive import norm_folder

    try:
        folder = norm_folder(req.folder)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if not req.email_ids and req.search is None:
        raise HTTPException(400, "nessuna email selezionata")
    return {"job_id": jobs.enqueue("assign_folder", {**req.model_dump(), "folder": folder})}


class SelExportReq(BaseModel):
    email_ids: list[int] | None = None
    search: dict | None = None
    format: str  # mbox | tgz


@app.post("/api/archive/export")
def selection_export(req: SelExportReq):
    if req.format not in FORMATS:
        raise HTTPException(400, "formato non valido")
    if not req.email_ids and req.search is None:
        raise HTTPException(400, "nessuna email selezionata")
    return {"job_id": jobs.enqueue("export_selection", req.model_dump())}


@app.post("/api/vacuum")
def vacuum():
    return {"job_id": jobs.enqueue("vacuum", {})}


# ----------------------------------------------------------------------
# Lavori, export, manutenzione

@app.get("/api/jobs")
def list_jobs(limit: int = 50):
    with db.conn() as c:
        rows = c.execute(
            """SELECT id,type,metrics,pause_requested,(params - 'ticket' - 'email_ids') || jsonb_build_object('count',jsonb_array_length(CASE WHEN jsonb_typeof(params->'email_ids')='array' THEN params->'email_ids' ELSE '[]' END)) AS params,status,progress, total, message, result, created_at, started_at, finished_at
               FROM jobs WHERE status <> 'cleared' ORDER BY (status IN ('held','waiting','filter_pending','paused','running')) DESC,id DESC LIMIT %s""", (limit,)).fetchall()
    return [job(row) for row in rows]


class JobsClean(BaseModel):
    what: str  # done | error


@app.post("/api/jobs/clean")
def jobs_clean(req: JobsClean):
    statuses = {"done": ("done", "cancelled"), "error": ("error",)}.get(req.what)
    if not statuses:
        raise HTTPException(400, "valore non valido")
    with db.conn() as c:
        # Deleting an intake would SET NULL on every imported email. Keep a
        # stripped reference for linked messages, outside history and exports.
        n = c.execute("""UPDATE jobs SET status='cleared', params='{}', metrics='{}',
                          log='', message=NULL, result=NULL, resume_state=NULL
                         WHERE status = ANY(%s)""", (list(statuses),)).rowcount
        c.execute("""DELETE FROM batch_work b USING jobs j
                     WHERE j.id=b.job_id AND j.status='cleared'""")
        c.execute("""DELETE FROM jobs j WHERE j.status='cleared'
                     AND j.light_history_key IS NULL
                     AND NOT EXISTS (SELECT 1 FROM emails e WHERE e.intake=j.id)""")
        c.commit()
    return {"deleted": n}


@app.get("/api/jobs/{jid}")
def get_job(jid: int):
    with db.conn() as c:
        j = c.execute("SELECT * FROM jobs WHERE id=%s AND status <> 'cleared'", (jid,)).fetchone()
    if not j:
        raise HTTPException(404)
    j["params"].pop("ticket",None)
    return job(j)


@app.post("/api/jobs/{jid}/recover")
def recover_light_job(jid:int,data:dict):
    """Restart only explicitly confirmed, non-destructive work using local resources."""
    with db.conn() as c:
        row=c.execute("""SELECT params FROM jobs WHERE id=%s AND type='light_pending'
                          AND status='held' FOR UPDATE""",(jid,)).fetchone()
        if not row:
            raise HTTPException(409,"Attività non più in attesa")
        old=row["params"]
        new=None
        if data.get("action")=="restart" and data.get("confirm") is True:
            if old.get("account_id") and old["original_type"]=="imap_sync":
                params={k:old[k] for k in ("account_id","date_from","date_to","full") if k in old}
                if not c.execute("SELECT id FROM accounts WHERE id=%s AND enabled",(params["account_id"],)).fetchone():
                    raise HTTPException(409,"Abilita prima l’account IMAP")
                new=jobs.enqueue_sync(c,params,cleanup=False)
                if new is None:
                    raise HTTPException(409,"Sincronizzazione in corso")
            elif old["original_type"]=="import_path" and data.get("path"):
                path=_resolve_import_path("1",str(data["path"]))
                if not os.path.exists(path):
                    raise HTTPException(404,"percorso inesistente")
                from psycopg.types.json import Jsonb
                params={"path":path,"display":os.path.basename(path),"vfolder":old.get("vfolder") or "Import/"+os.path.basename(path),"explicit_vfolder":bool(old.get("explicit_vfolder")),"cache_stream":bool(old.get("cache_stream"))}
                if old.get("resume"):
                    params["light_resume"]=old["resume"]
                new=c.execute("INSERT INTO jobs(type,params) VALUES('import_path',%s) RETURNING id",
                              (Jsonb(params),)).fetchone()["id"]
            else:
                raise HTTPException(400,"Parametri non validi")
        elif data.get("action")!="close":
            raise HTTPException(400,"Parametri non validi")
        if new:
            moved=c.execute("UPDATE emails SET intake=%s WHERE intake=%s",(new,jid)).rowcount
            if moved:
                c.execute("UPDATE jobs SET params=params||jsonb_build_object('recovered_members',%s::bigint) WHERE id=%s",(moved,new))
        c.execute("UPDATE jobs SET status='cancelled',finished_at=now() WHERE id=%s",(jid,))
        return {"job_id":new}


@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: int):
    with db.conn() as c:
        c.execute("UPDATE jobs SET params=params-'ticket', status='cancelled', finished_at=now() WHERE id=%s AND status='queued'", (jid,))
        c.execute("UPDATE jobs SET cancel_requested=true WHERE id=%s AND status IN ('running','paused')", (jid,))
        c.commit()
    return {"ok": True}


@app.post("/api/export")
def start_export(compress: bool = True,data:dict|None=None):
    data=data or {}
    fmt=data.get("format","backup")
    if fmt=="sqlite":
        params={"sqlite":True,"pending":data.get("pending") is True,"keep_filters":data.get("keep_filters") is True}
        if data.get("include_credentials") is True:
            if data.get("password"):
                if data.get("light_key"):
                    raise HTTPException(400,"Parametri non validi")
                params.update(ticket=ticket(data["password"]),portable=True)
                return {"job_id":jobs.enqueue("export",params)}
            import base64
            try:
                key=data["light_key"]
                if len(key)!=44 or len(base64.b64decode(key,validate=True))!=32:
                    raise ValueError()
            except (TypeError,KeyError,ValueError):
                raise HTTPException(400,"credentials.key non valida") from None
            params["ticket"]=encrypt(key)
        return {"job_id":jobs.enqueue("export",params)}
    if fmt in FORMATS:
        return {"job_id":jobs.enqueue("export_selection",{"format":fmt,"search":{}})}
    if fmt!="backup" or data.get("include_credentials") and not data.get("password"):
        raise HTTPException(400,"Formato o password non validi")
    key=ticket(data.get("password")) if data.get("include_credentials") else None
    return {"job_id": jobs.enqueue("export", {"compress":compress,"ticket":key,"pending":data.get("pending") is True})}


@app.get("/api/exports")
def list_exports():
    d = settings.export_dir
    if not os.path.isdir(d):
        return []
    out = []
    for fn in sorted(os.listdir(d), reverse=True):
        if fn.startswith(("mailarchive-", "selezione-", "filtro-")):
            out.append({"name": fn, "size": os.path.getsize(os.path.join(d, fn))})
    return out


@app.get("/api/exports/{name}")
def download_export(name: str):
    if "/" in name or not name.startswith(("mailarchive-", "selezione-", "filtro-")):
        raise HTTPException(400)
    p = os.path.join(settings.export_dir, name)
    if not os.path.isfile(p):
        raise HTTPException(404)
    return FileResponse(p, filename=name, media_type="application/octet-stream")


@app.delete("/api/exports/{name}")
def delete_export(name: str):
    if "/" in name or not name.startswith(("mailarchive-", "selezione-", "filtro-")):
        raise HTTPException(400)
    p = os.path.join(settings.export_dir, name)
    if not os.path.isfile(p):
        raise HTTPException(404)
    os.unlink(p)
    return {"ok": True}


class ImportExportReq(BaseModel):
    backup_password: str=""
    restore_filters: bool=False
    name: str


@app.post("/api/exports/import")
def import_export_file(req: ImportExportReq):
    """Importa un file di esportazione presente nella cartella export."""
    if "/" in req.name:
        raise HTTPException(400)
    p = os.path.join(settings.export_dir, req.name)
    if not os.path.isfile(p):
        raise HTTPException(404)
    return {"job_id": jobs.enqueue("import_archive", {"restore_filters":req.restore_filters,"ticket":ticket(req.backup_password),"path": p})}


@app.post("/api/reindex")
def reindex(only_errors: bool = False):
    return {"job_id": jobs.enqueue("reindex", {"only_errors": only_errors})}


@app.get("/api/config")
def config():
    return {
        "lang_priority": settings.lang_priority, "ocr_enabled": settings.ocr_enabled, "tz": settings.tz,
        "dedup_mode": settings.dedup_mode, "ms_oauth": bool(settings.ms_client_id),
        "ms_redirect_uri": settings.ms_redirect_uri,
        "ms_tenant":settings.ms_tenant,
    }


@app.exception_handler(PurgedError)
def _purged(_req: Request, exc: PurgedError):
    return JSONResponse({"detail": tr(str(exc))}, status_code=410)


@app.exception_handler(KeyError)
def _keyerr(_req: Request, exc: KeyError):
    return JSONResponse({"detail": tr(f"non trovato: {exc}")}, status_code=404)



from .uploads import router as upload_router
app.include_router(upload_router)

from .indexing import router as indexing_router
app.include_router(indexing_router)
from .addresses import router as address_router
app.include_router(address_router)
from .batches import router as batch_router
app.include_router(batch_router)
from .deposit_backend import router as deposit_router
app.include_router(deposit_router)


@app.post("/api/integrity")
def check_archive():
    return {"job_id":jobs.enqueue("integrity",{})}


@app.get("/api/protection")
def protection_settings():
    from . import protection
    with db.conn() as c:
        p=protection.options(c)
        alerts=c.execute("""SELECT id,type FROM jobs WHERE status<>'cleared' AND (status='error' OR message LIKE 'STOP %'
            OR coalesce(result->>'errors','0') NOT IN ('0','[]','false')
            OR coalesce(result->>'cleanup_skipped','0')!='0') ORDER BY id DESC LIMIT 10""").fetchall()
        return dict(p,low=protection.low(p),alerts=alerts)


@app.post("/api/protection")
def save_protection(data:dict):
    from . import protection
    with db.conn() as c:
        try:
            protection.save(c,data)
        except ValueError as exc:
            raise HTTPException(400,str(exc))
    return data


@app.get("/api/overview")
def overview():
    with db.conn() as c:
        result=c.execute("SELECT count(*) AS messages,coalesce(sum(raw_size),0) AS bytes FROM emails WHERE purged_at IS NULL").fetchone()
        result["months"]=c.execute("""SELECT to_char(date AT TIME ZONE %s,'YYYY-MM') AS period,count(*) AS messages FROM emails WHERE purged_at IS NULL AND date IS NOT NULL GROUP BY 1 ORDER BY 1 DESC LIMIT 12""",(settings.tz,)).fetchall()
        result["accounts"]=c.execute("""SELECT a.id,a.name,count(e.id) AS messages,coalesce(sum(e.raw_size),0) AS bytes FROM accounts a
LEFT JOIN (SELECT DISTINCT account_id,email_id FROM email_locations WHERE account_id IS NOT NULL) l ON a.id=l.account_id
LEFT JOIN emails e ON e.id=l.email_id AND e.purged_at IS NULL GROUP BY a.id,a.name ORDER BY count(e.id) DESC,a.name""").fetchall()
        result["saved"]=c.execute("""SELECT coalesce(sum((refs.n-1)*b.size),0) AS saved FROM (SELECT blob_sha256 AS hash,count(*) AS n FROM mime_parts WHERE blob_sha256 IS NOT NULL GROUP BY blob_sha256 HAVING count(*)>1) refs JOIN blobs b ON b.sha256=refs.hash""").fetchone()["saved"]
        return result


@app.get("/api/duplicates")
def duplicates(page:int=1):
    with db.conn() as c:
        return c.execute("""SELECT MIN(id) AS anchor,MIN(subject) AS subject,from_addr,COUNT(*) AS copies,
       COUNT(DISTINCT raw_sha256) AS variants,SUM(raw_size) AS bytes
       FROM emails WHERE purged_at IS NULL AND msgid_norm IS NOT NULL AND msgid_norm<>''
       GROUP BY msgid_norm,from_addr HAVING COUNT(*)>1
       ORDER BY COUNT(*) DESC,MIN(id) LIMIT 26 OFFSET %s""",((max(1,page)-1)*25,)).fetchall()


@app.get("/api/largest")
def largest(page:int=1):
    with db.conn() as c:
        return c.execute("""SELECT p.email_id,p.path,e.raw_sha256,p.filename,p.size,e.subject FROM mime_parts p JOIN emails e ON e.id=p.email_id
WHERE p.is_attachment AND p.size>0 AND e.purged_at IS NULL ORDER BY p.size DESC,p.id LIMIT 51 OFFSET %s""",((max(1,page)-1)*50,)).fetchall()


@app.get("/api/smart")
def smart():
    with db.conn() as c:
        return c.execute("SELECT name,criteria::json AS criteria FROM smart_folders ORDER BY name").fetchall()


@app.post("/api/smart")
def save_smart(data:dict):
    import json
    if isinstance(data.get("replace"),list):
        with db.conn() as c:
            c.execute("LOCK TABLE smart_folders IN EXCLUSIVE MODE")
            if c.execute("SELECT name,criteria::json AS criteria FROM smart_folders ORDER BY name").fetchall()!=data.get("previous"):
                raise HTTPException(409,"Reload smart folders")
            c.execute("DELETE FROM smart_folders")
            for i,row in enumerate(data["replace"]):
                name=row["name"].strip()
                if not name or len(name)>150 or not isinstance(row["criteria"],dict):
                    raise HTTPException(400,"Invalid smart folder")
                c.execute("INSERT INTO smart_folders VALUES(%s,%s)",(name,json.dumps(dict(row["criteria"],_order=i))))
        return {}
    name=str(data.get("name","")).strip()
    if not name or len(name)>150:
        raise HTTPException(400,"Invalid name")
    with db.conn() as c:
        if data.get("remove"):
            c.execute("DELETE FROM smart_folders WHERE name=%s",(name,))
        elif isinstance(data.get("criteria"),dict):
            if not c.execute("INSERT INTO smart_folders VALUES(%s,%s) ON CONFLICT DO NOTHING RETURNING name",
                             (name,json.dumps(data["criteria"]))).fetchone():
                raise HTTPException(409,"Name already used")
        else:
            raise HTTPException(400,"Invalid search")
    return {}


@app.post("/api/restore-imap")
def restore_imap(data:dict):
    if "resume" in data:
        with db.conn() as c:
            row=c.execute("""UPDATE jobs SET status='queued',cancel_requested=false,pause_requested=false,finished_at=NULL
                WHERE id=%s AND type='restore_imap' AND status IN ('cancelled','error') RETURNING id""",(int(data["resume"]),)).fetchone()
            if not row:
                raise HTTPException(409,"Cannot resume")
            return {"job_id":row["id"]}
    if not data.get("email_ids") and not isinstance(data.get("search"),dict):
        raise HTTPException(400,"Select messages")
    return {"job_id":jobs.enqueue("restore_imap",data)}


@app.post("/api/remove-attachment")
def remove_attachment(data:dict):
    from . import archive,store
    mid=int(data["email_id"])
    paths=data.get("paths",[data.get("path")])
    with db.conn() as c,c.cursor() as cur:
        row=cur.execute("""SELECT * FROM emails WHERE id=%s AND purged_at IS NULL
            AND raw_fallback IS NULL FOR UPDATE""",(mid,)).fetchone()
        if not isinstance(paths,list) or not paths or not all(paths) or not row or row["raw_sha256"]!=data["raw_sha256"] or not store.verify_email(cur,mid):
            raise HTTPException(409,"Message changed or unavailable")
        refs=archive._blob_refs(cur,[mid])
        for path in paths:
            part=cur.execute("""DELETE FROM mime_parts WHERE email_id=%s AND path=%s AND is_attachment
                AND kind='leaf' AND extract_status!='running' RETURNING parent_path,lead""",(mid,path)).fetchone()
            if not part:
                raise HTTPException(409,"Invalid or busy part")
            cur.execute("""INSERT INTO mime_parts(email_id,path,parent_path,kind,header_raw,sep,lead,body_raw,content_type,size,extract_status)
                VALUES(%s,%s,%s,'leaf',%s,%s,%s,%s,'application/x-removed',0,'skipped')""",
                (mid,path,part["parent_path"],b"Content-Type: application/x-removed",b"\r\n\r\n",part["lead"],b""))
        raw=store.load_raw(cur,mid)
        atts=[n for n in ms.parse(raw).walk() if n.is_attachment]
        if len(atts)!=row["attachment_count"]-len(paths):
            raise HTTPException(409,"Unexpected attachment count")
        names=", ".join(n.filename or f"senza-nome.{n.content_type.split('/')[-1]}" for n in atts)
        cur.execute("INSERT INTO stripped_messages VALUES(%s,%s)",(mid,row["raw_sha256"]))
        cur.execute("""UPDATE emails SET raw_sha256=%s,raw_size=%s,attachments=%s,attachment_count=%s,
            tsv=setweight(safe_tsv(subject),'A') || setweight(safe_tsv(concat_ws(' ',from_addr,to_addrs,cc_addrs,bcc_addrs,reply_to)),'B')
            || setweight(safe_tsv(%s),'B') || setweight(body_tsv,'C') WHERE id=%s""",
            (store.sha256(raw),len(raw),names,len(atts),names,mid))
        archive.gc_blobs(cur,refs)
    return {"ok":True}


@app.post("/api/duplicate-plan")
def duplicate_plan(data:dict):
    orders=['raw_size DESC', 'attachment_count DESC,raw_size DESC', 'date DESC NULLS LAST', 'date ASC NULLS LAST']
    mode=int(data["mode"])
    if mode not in range(1,5):
        raise HTTPException(400,"Invalid mode")
    with db.conn() as c:
        return c.execute("""WITH ranked AS (
 SELECT id,subject,raw_size,
 first_value(id) OVER (PARTITION BY msgid_norm,coalesce(from_addr,'') ORDER BY SORT_KEY,id DESC) AS keeper
 FROM emails WHERE purged_at IS NULL AND msgid_norm IS NOT NULL AND msgid_norm<>''
) SELECT * FROM ranked WHERE id<>keeper ORDER BY keeper,id""".replace("SORT_KEY",orders[mode-1])).fetchall()
