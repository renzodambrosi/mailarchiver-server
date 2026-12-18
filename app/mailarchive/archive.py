"""Eliminazione dall'archivio locale.

- purge ("solo dati"): l'email va nel cestino locale. Restano data, mittente, destinatari, oggetto,
  nomi degli allegati, intestazioni, Message-ID, hash dell'originale e provenienza (cartella/UID sul server):
  quanto basta per riconoscerla e per non riscaricarla. Allegati, corpo e testo indicizzato vengono eliminati.
- full ("completa"): la riga viene cancellata del tutto; una successiva sincronizzazione IMAP la riscarica.

I contenuti (blob) non più referenziati da nessuna email vengono eliminati subito. Lo spazio su disco viene
riutilizzato da Postgres; per restituirlo al sistema operativo c'è il lavoro "Compatta database" (VACUUM FULL).
"""
from __future__ import annotations

import os

from . import db
from .jobs import JobCtx

BATCH = 200


def gc_blobs(cur, shas) -> int:
    shas = [s for s in set(shas) if s]
    if not shas:
        return 0
    cur.execute(
        """DELETE FROM blobs b WHERE b.sha256 = ANY(%s)
             AND NOT EXISTS (SELECT 1 FROM mime_parts p WHERE p.blob_sha256 = b.sha256)
             AND NOT EXISTS (SELECT 1 FROM emails e WHERE e.raw_fallback = b.sha256)
           RETURNING size""",
        (shas,),
    )
    return sum(r["size"] for r in cur.fetchall())


def _blob_refs(cur, ids) -> list[str]:
    cur.execute("SELECT blob_sha256 FROM mime_parts WHERE email_id = ANY(%s) AND blob_sha256 IS NOT NULL", (ids,))
    shas = [r["blob_sha256"] for r in cur.fetchall()]
    cur.execute("SELECT raw_fallback FROM emails WHERE id = ANY(%s) AND raw_fallback IS NOT NULL", (ids,))
    return shas + [r["raw_fallback"] for r in cur.fetchall()]


def purge_emails(cur, ids: list[int]) -> tuple[int, int]:
    """Riduce le email ai soli dati identificativi. Ritorna (email, byte di blob liberati)."""
    if not ids:
        return 0, 0
    shas = _blob_refs(cur, ids)
    cur.execute(
        """UPDATE emails e SET
             purged_at = now(),
             purged_headers = (SELECT p.header_raw FROM mime_parts p WHERE p.email_id = e.id AND p.parent_path IS NULL),
             preview = left(regexp_replace(e.body_text, '\\s+', ' ', 'g'), 200),
             body_text = '',
             raw_fallback = NULL,
             body_tsv = NULL,
             tsv = setweight(safe_tsv(e.subject), 'A')
                   || setweight(safe_tsv(e.from_addr || ' ' || e.to_addrs || ' ' || e.cc_addrs || ' ' || e.bcc_addrs), 'B')
                   || setweight(safe_tsv(e.attachments), 'B')
           WHERE e.id = ANY(%s) AND e.purged_at IS NULL
           RETURNING e.id""",
        (ids,),
    )
    done = [r["id"] for r in cur.fetchall()]
    cur.execute("DELETE FROM mime_parts WHERE email_id = ANY(%s)", (done,))
    return len(done), gc_blobs(cur, shas)


def delete_emails(cur, ids: list[int]) -> tuple[int, int]:
    """Cancella completamente le email (cartelle e provenienza incluse)."""
    if not ids:
        return 0, 0
    shas = _blob_refs(cur, ids)
    cur.execute("DELETE FROM emails WHERE id = ANY(%s) RETURNING id", (ids,))
    n = len(cur.fetchall())
    return n, gc_blobs(cur, shas)


def resolve_target_ids(params: dict) -> list[int]:
    from .search import resolve_ids

    if params.get("email_ids"):
        return [int(x) for x in params["email_ids"]]
    if params.get("search") is not None:
        return resolve_ids(params["search"])
    raise ValueError("nessuna email selezionata")


def archive_delete_job(ctx: JobCtx):
    mode = ctx.params.get("mode")
    if mode not in ("purge", "full"):
        raise ValueError("modalità non valida")
    ids = resolve_target_ids(ctx.params)
    ctx.update(total=len(ids), progress=0, force=True)
    done = freed = 0
    fn = purge_emails if mode == "purge" else delete_emails
    for i in range(0, len(ids), BATCH):
        ctx.check_cancel()
        with db.conn() as c, c.cursor() as cur:
            n, b = fn(cur, ids[i:i + BATCH])
            c.commit()
        done += n
        freed += b
        ctx.update(progress=min(i + BATCH, len(ids)), message=f"{done} email elaborate")
    what = "spostate nel cestino locale (solo dati)" if mode == "purge" else "eliminate completamente"
    mb = freed / 1048576
    return {"emails": done, "freed_bytes": freed, "mode": mode}, f"{done} email {what}; liberati {mb:.1f} MB di allegati/contenuti"


def vacuum_job(ctx: JobCtx):
    """Restituisce al sistema operativo lo spazio liberato (blocca le tabelle durante l'esecuzione)."""
    import psycopg

    from .config import settings

    with psycopg.connect(settings.db_dsn, autocommit=True) as c:
        before = c.execute("SELECT pg_database_size(current_database())").fetchone()[0]
        for i, t in enumerate(("blobs", "mime_parts", "emails", "email_locations")):
            ctx.update(progress=i, total=4, message=f"compatto {t}…", force=True)
            c.execute(f"VACUUM (FULL, ANALYZE) {t}")
        after = c.execute("SELECT pg_database_size(current_database())").fetchone()[0]
    freed = max(0, before - after) / 1048576
    return {"before": before, "after": after}, f"database compattato: liberati {freed:.1f} MB su disco"


# ----------------------------------------------------------------------
# Cartelle

def norm_folder(path: str) -> str:
    segs = [x.strip() for x in (path or "").replace("\\", "/").split("/")]
    if not path or any(not x for x in segs):
        raise ValueError("nome di cartella non valido (usa / per le sottocartelle, senza parti vuote)")
    return "/".join(segs)


def assign_folder_job(ctx: JobCtx):
    folder = norm_folder(ctx.params.get("folder", ""))
    exclusive = bool(ctx.params.get("exclusive"))
    ids = resolve_target_ids(ctx.params)
    ctx.update(total=len(ids), progress=0, force=True)
    with db.conn() as c:
        c.execute("INSERT INTO folders(path) VALUES (%s) ON CONFLICT DO NOTHING", (folder,))
        c.commit()
    for i in range(0, len(ids), 1000):
        ctx.check_cancel()
        chunk = ids[i:i + 1000]
        with db.conn() as c:
            c.execute(
                """INSERT INTO email_locations (email_id, vfolder, source_type, source_path)
                   SELECT x, %s, 'manual', 'assegnata manualmente' FROM unnest(%s::bigint[]) AS x
                   ON CONFLICT DO NOTHING""", (folder, chunk))
            c.execute("UPDATE email_locations SET hidden=false WHERE email_id = ANY(%s) AND vfolder=%s AND hidden",
                      (chunk, folder))
            if exclusive:
                c.execute("UPDATE email_locations SET hidden=true WHERE email_id = ANY(%s) AND vfolder<>%s AND NOT hidden",
                          (chunk, folder))
            c.commit()
        ctx.update(progress=min(i + 1000, len(ids)))
    how = " (tolte dalle altre cartelle)" if exclusive else ""
    return {"emails": len(ids), "folder": folder, "exclusive": exclusive}, \
        f"{len(ids)} email assegnate a {folder}{how}"


# ----------------------------------------------------------------------
# Esportazione di una selezione in mbox o .tar.gz di EML

def _safe_name(s: str, maxlen: int = 90) -> str:
    import re

    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", s or "").strip(" .")
    return (s[:maxlen].rstrip(" .") or "senza oggetto")


def export_selection_job(ctx: JobCtx):
    import io
    import re
    import tarfile
    import time as _t
    from datetime import datetime, timezone
    from email.utils import parseaddr

    from .config import settings
    from .store import load_raw

    fmt = ctx.params.get("format")
    if fmt not in ("mbox", "tgz"):
        raise ValueError("formato non valido")
    ensure_writable(settings.export_dir)
    ids = resolve_target_ids(ctx.params)
    ctx.update(total=len(ids), progress=0, force=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = "selezione"
    if ctx.params.get("prefix") == "filtro":
        prefix = "filtro-" + _safe_name(ctx.params.get("filter") or "", 40).replace(" ", "_")
    name = f"{prefix}-{stamp}." + ("mbox" if fmt == "mbox" else "tar.gz")
    final = os.path.join(settings.export_dir, name)
    tmp = os.path.join(settings.export_dir, "." + name + ".part")
    n = skipped = 0
    used: set[str] = set()
    try:
        out = open(tmp, "wb")
        tar = tarfile.open(fileobj=out, mode="w:gz") if fmt == "tgz" else None
        for i in range(0, len(ids), 200):
            ctx.check_cancel()
            chunk = ids[i:i + 200]
            with db.conn() as c, c.cursor() as cur:
                metas = {r["id"]: r for r in cur.execute(
                    """SELECT e.id, e.date, e.subject, e.from_addr, e.purged_at,
                              (SELECT l.vfolder FROM email_locations l WHERE l.email_id=e.id AND NOT l.hidden
                               ORDER BY l.id LIMIT 1) AS vfolder
                       FROM emails e WHERE e.id = ANY(%s)""", (chunk,)).fetchall()}
                for eid in chunk:
                    m = metas.get(eid)
                    if not m:
                        continue
                    if m["purged_at"]:
                        skipped += 1
                        continue
                    raw = load_raw(cur, eid)
                    d = m["date"] or datetime.now(timezone.utc)
                    if tar is None:
                        sender = parseaddr(m["from_addr"] or "")[1] or "MAILER-DAEMON"
                        out.write(f"From {sender.replace(' ', '_')} {d.astimezone(timezone.utc).strftime('%a %b %d %H:%M:%S %Y')}\n".encode())
                        out.write(re.sub(rb"(?m)^(>*From )", rb">\1", raw))
                        if not raw.endswith(b"\n"):
                            out.write(b"\n")
                        out.write(b"\n")
                    else:
                        folder = "/".join(_safe_name(x, 60) for x in (m["vfolder"] or "Archivio").split("/"))
                        from zoneinfo import ZoneInfo

                        local = d.astimezone(ZoneInfo(settings.tz))
                        base = f"{folder}/{local.strftime('%Y-%m-%d %H%M')} - {_safe_name(m['subject'])}"
                        fn, k = base + ".eml", 2
                        while fn in used:
                            fn, k = f"{base} ({k}).eml", k + 1
                        used.add(fn)
                        ti = tarfile.TarInfo(fn)
                        ti.size = len(raw)
                        ti.mtime = int(d.timestamp()) if m["date"] else int(_t.time())
                        tar.addfile(ti, io.BytesIO(raw))
                    n += 1
            ctx.update(progress=min(i + 200, len(ids)), message=f"esportate {n}")
        if tar is not None:
            tar.close()
        out.close()
        os.replace(tmp, final)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    msg = f"creato {name}: {n} email"
    if skipped:
        msg += f" ({skipped} nel cestino locale escluse: non hanno più il contenuto)"
    return {"file": name, "emails": n, "skipped_purged": skipped, "size": os.path.getsize(final)}, msg


def move_folder_job(ctx: JobCtx):
    """Sposta/rinomina una cartella con le sottocartelle (src -> dst). Se dst esiste già, le cartelle si uniscono."""
    src = norm_folder(ctx.params["src"])
    dst = norm_folder(ctx.params["dst"])
    if dst == src or dst.startswith(src + "/"):
        raise ValueError("non si può spostare una cartella dentro sé stessa")
    ctx.update(total=1, progress=0, message=f"sposto {src} in {dst}", force=True)

    def esc(v):
        return v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    like = esc(src) + "/%"
    newpath = "(%(dst)s || substr(vfolder, length(%(src)s) + 1))"
    p = {"src": src, "dst": dst, "like": like}
    with db.conn() as c:
        # posizioni che, spostate, coinciderebbero con una già presente: si uniscono a quella
        c.execute(
            f"""UPDATE email_locations t SET hidden = t.hidden AND s.hidden
                FROM email_locations s
                WHERE (s.vfolder = %(src)s OR s.vfolder LIKE %(like)s)
                  AND t.email_id = s.email_id AND t.vfolder = (%(dst)s || substr(s.vfolder, length(%(src)s) + 1))
                  AND coalesce(t.account_id, 0) = coalesce(s.account_id, 0)
                  AND coalesce(t.folder, '') = coalesce(s.folder, '') AND coalesce(t.uid, 0) = coalesce(s.uid, 0)""", p)
        c.execute(
            """DELETE FROM email_locations s
               WHERE (s.vfolder = %(src)s OR s.vfolder LIKE %(like)s)
                 AND EXISTS (SELECT 1 FROM email_locations t
                             WHERE t.email_id = s.email_id
                               AND t.vfolder = (%(dst)s || substr(s.vfolder, length(%(src)s) + 1))
                               AND coalesce(t.account_id, 0) = coalesce(s.account_id, 0)
                               AND coalesce(t.folder, '') = coalesce(s.folder, '')
                               AND coalesce(t.uid, 0) = coalesce(s.uid, 0))""", p)
        n = c.execute(
            f"""UPDATE email_locations SET vfolder = {newpath}
                WHERE vfolder = %(src)s OR vfolder LIKE %(like)s""", p).rowcount
        # cartelle create dall'utente
        c.execute(
            f"""INSERT INTO folders(path)
                SELECT (%(dst)s || substr(path, length(%(src)s) + 1)) FROM folders
                WHERE path = %(src)s OR path LIKE %(like)s ON CONFLICT DO NOTHING""", p)
        c.execute("DELETE FROM folders WHERE path = %(src)s OR path LIKE %(like)s", p)
        # le email future con il vecchio percorso vanno nel nuovo; si aggiornano anche gli spostamenti precedenti
        c.execute(
            """UPDATE folder_moves SET dst = %(dst)s || substr(dst, length(%(src)s) + 1)
               WHERE dst = %(src)s OR dst LIKE %(like)s""", p)
        c.execute("""INSERT INTO folder_moves(src, dst) VALUES (%(src)s, %(dst)s)
                     ON CONFLICT (src) DO UPDATE SET dst = EXCLUDED.dst, created_at = now()""", p)
        c.execute("DELETE FROM folder_moves WHERE src = dst")
        c.commit()
    ctx.update(progress=1, force=True)
    return {"src": src, "dst": dst, "locations": n}, f"cartella {src} spostata in {dst} ({n} collocazioni aggiornate)"


def ensure_writable(path: str, what: str = "EXPORT_DIR"):
    """Errore comprensibile se la cartella montata non è scrivibile dall'utente del container."""
    os.makedirs(path, exist_ok=True)
    if not os.access(path, os.W_OK):
        uid = os.getuid()
        raise PermissionError(
            f"la cartella {what} non è scrivibile dall'applicazione (utente {uid}). "
            f"Sul server esegui: sudo chown {uid}:{os.getgid()} <cartella {what} indicata nel .env> "
            "e riavvia con docker compose up -d")
