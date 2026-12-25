"""Processo worker: esegue i lavori in coda ed estrae/indicizza il testo delle parti."""
from __future__ import annotations

import logging
import os
import threading
import time
import traceback

from . import db, jobs, batches
from .config import settings
from .extract import extract
from .store import part_content

log = logging.getLogger("worker")


def _handlers():
    from .light import migrate
    from .existing_takeout import run as link_takeout
    from .filters import filter_run_job

    from .archive import archive_delete_job, assign_folder_job, export_selection_job, move_folder_job, vacuum_job
    from .export import export_job, import_archive_job
    from .imap_client import delete_job, sync_job, restore_job
    from .importers.files import run_import_job

    def reindex(ctx):
        from .indexing import BASE,criteria
        group=ctx.params.get("group") or ("errors" if ctx.params.get("only_errors") else None)
        where,args=criteria(group,ctx.params.get("mime"),ctx.params.get("office")) if group else (BASE,())
        with db.conn() as c:
            n=c.execute(f"""UPDATE mime_parts p SET extract_status='pending'
                WHERE {where} AND extract_status NOT IN ('running','pending')""",args).rowcount
            c.commit()
        return {"parts": n}, f"{n} parti rimesse in coda di indicizzazione"

    from .integrity import check
    return {
        "import_path": run_import_job,
        "light": migrate,
        "takeout_link": link_takeout,
        "restore_imap": restore_job,
        "imap_sync": sync_job,
        "imap_delete": delete_job,
        "export": export_job,
        "import_archive": import_archive_job,
        "reindex": reindex,
        "archive_delete": archive_delete_job,
        "vacuum": vacuum_job,
        "integrity": check,
        "assign_folder": assign_folder_job,
        "filter_run": filter_run_job,
        "move_folder": move_folder_job,
        "export_selection": export_selection_job,
    }


def quiet_sync(job,result):
    return (job["type"]=="imap_sync" and not job["batch"] and job["params"].get("scheduled")
            and result.get("new")==0 and result.get("errors")==0
            and not result.get("cleaned") and not result.get("cleanup_skipped"))


def job_loop():
    handlers = _handlers()
    while True:
        job = ctx = None
        try:
            job = jobs.claim()
            if not job:
                time.sleep(2)
                continue
            ctx = jobs.JobCtx(job)
            fn = batches.run if job["batch"] else handlers.get(job["type"])
            if not fn:
                raise ValueError(f"tipo di lavoro sconosciuto: {job['type']}")
            log.info("Starting job %s %s", job["id"], job["type"])
            from . import protection
            protection.check()
            from .capacity import job as enforce_quota
            enforce_quota(job["type"])
            result, message = fn(ctx)
            if ctx.params.get("recovered") and job["type"] in ("import_path","imap_sync"):
                with db.conn() as c:
                    result["new"]=c.execute("SELECT count(*) n FROM emails WHERE intake=%s",(ctx.id,)).fetchone()["n"]
            ctx.flush(force=True)
            if not job["batch"] and batches.stage(ctx,result,message):
                continue
            if quiet_sync(job,result):
                with db.conn() as c:
                    c.execute("DELETE FROM jobs WHERE id=%s",(ctx.id,))
                continue
            jobs.finish(job["id"], "done", message, result)
        except jobs.Cancelled:
            jobs.finish(job["id"], "cancelled", "annullato dall'utente", log_tail=ctx.unsaved())
        except Exception as e:  # noqa: BLE001
            log.exception("Job failed")
            if job:
                jobs.finish(job["id"], "error", str(e), log_tail=(ctx.unsaved() if ctx else "")+traceback.format_exc()[-4000:])
            else:
                time.sleep(5)


def process_part(row: dict):
    if (row.get("size") or 0)>settings.max_extract_bytes:
        return _save_part(row,dict(text=None,lang=None,method=None,ocr=False,status="skipped",error="MAX_EXTRACT_BYTES"))
    # A saturated pool is not an extraction failure. Keep the claimed part
    # until a connection is available, without repeating expensive OCR.
    while True:
        try:
            with db.conn() as c, c.cursor() as cur:
                meta, data = part_content(cur, row["email_id"], row["path"])
            break
        except db.PoolTimeout:
            time.sleep(2)
        except Exception as exc:
            return _save_part(row, _part_error(row, exc))
    try:
        res = extract(row["content_type"], row["filename"], row["charset"], data)
    except Exception as e:  # noqa: BLE001
        res = _part_error(row, e)
    _save_part(row, res)
    if res.get("status") == "error":
        log.warning("Indexing error: part=%s email=%s mime=%s reason=%s",
                    row["id"], row["email_id"], row["content_type"], res.get("error"))


def _part_error(row, exc):
    log.exception("Part %s", row["id"])
    return dict(text=None, lang=None, method=None, ocr=False, status="error", error=str(exc)[:1000])


def _save_part(row, res):
    while True:
        try:
            return _write_part(row, res)
        except db.PoolTimeout:
            time.sleep(2)


def _write_part(row, res):
    with db.conn() as c:
        c.execute(
            """UPDATE mime_parts SET extract_status=%s, extract_method=%s, extract_error=%s, text_content=%s,
                 text_lang=%s, ocr=%s, extracted_at=now(), tsv = CASE WHEN %s::text IS NULL THEN NULL ELSE safe_tsv(left(%s, 500000)) END
               WHERE id=%s""",
            (res["status"], res["method"], res["error"], res["text"], res["lang"], res["ocr"],
             res["text"], res["text"], row["id"]),
        )
        c.commit()


def _extract_next():
    from . import protection
    with db.conn() as c:
        from .capacity import check
        try:
            check(conn=c)
        except OSError:
            return False
        if protection.low(protection.options(c)):
            return False
        row = c.execute(
            """UPDATE mime_parts SET extract_status='running'
               WHERE id = (SELECT id FROM mime_parts WHERE extract_status='pending'
                           ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
               RETURNING id, email_id, path, content_type, filename, charset, size""").fetchone()
    if not row:
        return False
    process_part(row)
    return True


def _extraction_worker():
    while True:
        try:
            if not _extract_next():
                time.sleep(3)
        except Exception:
            log.exception("Extraction loop")
            time.sleep(5)


def extraction_loop():
    # A slow attachment must not hold up the next claim by another worker.
    for _ in range(max(1, settings.extract_workers) - 1):
        threading.Thread(target=_extraction_worker, daemon=True).start()
    _extraction_worker()


def scheduler_loop():
    from datetime import datetime, timezone, timedelta
    last_cleanup = 0.0
    while True:
        try:
            with db.conn() as c:
                from . import protection
                protection.schedule(c)
                if time.time() - last_cleanup >= 600:
                    last_cleanup = time.time()
                    if n := jobs.clean_old_history(c):
                        log.info("Old jobs removed from the list: %s", n)
                c.execute("UPDATE accounts SET last_check_at=now() WHERE enabled AND sync_minutes>0 AND last_check_at IS NULL")
                due=c.execute("""SELECT id,sync_days,auto_filters FROM accounts a WHERE enabled AND sync_minutes>0
                    AND (CASE WHEN auth_type='oauth2_ms' THEN oauth_enc IS NOT NULL ELSE secret_enc IS NOT NULL END)
                    AND last_check_at+sync_minutes*interval '1 minute'<=now()
                    AND NOT EXISTS (SELECT 1 FROM jobs WHERE type='imap_sync' AND status IN ('queued','running','paused')
                    AND params->>'account_id'=a.id::text) FOR UPDATE OF a SKIP LOCKED""").fetchall()
                for a in due:
                    params={"account_id":a["id"],"scheduled":True,"auto_filters":a["auto_filters"]}
                    if a["sync_days"]>0:
                        params["date_from"]=(datetime.now(timezone.utc)-timedelta(days=a["sync_days"])).isoformat()
                    if not jobs.enqueue_sync(c,params):
                        continue
                c.commit()
        except Exception:
            log.exception("Scheduler")
        time.sleep(30)


def main(init=True):
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(name)s %(levelname)s %(message)s")
    if init:
        db.init_schema()
    with db.conn() as c:
        c.execute("UPDATE mime_parts SET extract_status='pending' WHERE extract_status='running'")
        from .recovery import restart
        restart(c)
        c.execute("UPDATE jobs SET status='error', message='interrotto dal riavvio', finished_at=now() "
                  "WHERE status IN ('running','paused')")
        c.commit()
    for _ in range(int(os.environ.get("JOB_CONCURRENCY", "2"))):
        threading.Thread(target=job_loop, daemon=True).start()
    threading.Thread(target=scheduler_loop, daemon=True).start()


    threading.Thread(target=batches.loop, daemon=True).start()
    from .addresses import loop
    threading.Thread(target=loop,daemon=True).start()
    extraction_loop()


if __name__ == "__main__":
    main()
