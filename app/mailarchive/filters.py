"""Filtri: regole create da una ricerca, applicate in ordine alle email nuove (sincronizzazioni e importazioni).

Ogni email nuova viene confrontata con i filtri attivi dal primo all'ultimo: il primo che corrisponde esegue la
sua coda di azioni e gli altri non vengono più considerati. Un filtro senza azioni ferma comunque la valutazione
(serve per le eccezioni da mettere prima di un filtro più generale).

La coda viene eseguita da un unico lavoro ("Azioni del filtro"), un'azione dopo l'altra: se una fallisce le
successive non vengono eseguite (per esempio non si cancella dal server se l'esportazione non è riuscita).
Un'azione che elimina le email dall'archivio può essere solo l'ultima.

Se un filtro attivo cerca nel testo o negli allegati, le email vengono valutate solo quando i loro allegati sono
stati indicizzati; altrimenti subito.
"""
from __future__ import annotations

import logging
import time

from psycopg.types.json import Jsonb

from . import db, jobs
from .search import build_where

log = logging.getLogger(__name__)

ACTIONS = ("none", "assign", "export", "adel", "del")
BATCH = 2000
MAX_ACTIONS = 10
LABELS = {"assign": "Assegna a cartella", "export": "Esporta in un file", "adel": "Elimina dall'archivio locale",
          "del": "Elimina dal server IMAP"}


def validate_action(action: str, params: dict | None) -> dict:
    p = dict(params or {})
    if action not in ACTIONS:
        raise ValueError("azione non valida")
    if action == "none":
        return {}
    if action == "assign":
        from .archive import norm_folder

        return {"folder": norm_folder(p.get("folder", "")), "exclusive": bool(p.get("exclusive"))}
    if action == "export":
        if p.get("format") not in ("mbox", "tgz"):
            raise ValueError("formato non valido")
        return {"format": p["format"]}
    if action == "adel":
        return {"mode": "full" if p.get("mode") == "full" else "purge"}
    if action == "del":
        with db.conn() as c:
            if not c.execute("SELECT 1 FROM accounts WHERE id=%s", (int(p.get("account_id") or 0),)).fetchone():
                raise ValueError("account IMAP non valido")
        if p.get("mode") not in ("trash", "permanent"):
            raise ValueError("modalità non valida")
        return {"account_id": int(p["account_id"]), "mode": p["mode"], "delete_local": bool(p.get("delete_local"))}
    return p


def is_terminal(a: dict) -> bool:
    """Azione che elimina le email dall'archivio: dopo non ne possono seguire altre."""
    return a["type"] == "adel" or (a["type"] == "del" and bool((a.get("params") or {}).get("delete_local")))


def validate_actions(actions: list) -> list:
    out = []
    if len(actions) > MAX_ACTIONS:
        raise ValueError(f"al massimo {MAX_ACTIONS} azioni per filtro")
    for a in actions:
        t = a.get("type")
        if t == "none" or t not in ACTIONS:
            raise ValueError("azione non valida")
        if out and is_terminal(out[-1]):
            raise ValueError("dopo un'azione che elimina le email dall'archivio non si possono aggiungere altre azioni")
        out.append({"type": t, "params": validate_action(t, a.get("params"))})
    return out


def action_detail(a: dict, accnames: dict) -> str:
    p = a.get("params") or {}
    if a["type"] == "assign":
        return p.get("folder", "") + (" (solo questa)" if p.get("exclusive") else "")
    if a["type"] == "export":
        return "mbox" if p.get("format") == "mbox" else "EML in .tar.gz"
    if a["type"] == "adel":
        return "completa" if p.get("mode") == "full" else "solo dati (cestino locale)"
    if a["type"] == "del":
        return (f'{accnames.get(p.get("account_id"), "?")} · '
                + ("definitiva" if p.get("mode") == "permanent" else "cestino del server")
                + (" · anche dall'archivio locale" if p.get("delete_local") else ""))
    return ""


def filter_run_job(ctx):
    """Esegue in ordine la coda di azioni di un filtro sulle email indicate (o su quelle trovate dai criteri)."""
    from .archive import archive_delete_job, assign_folder_job, export_selection_job
    from .imap_client import delete_job
    from .search import resolve_ids

    base = dict(ctx.params)
    actions = validate_actions(base.get("actions") or [])
    if base.get("criteria") is not None:
        ids = resolve_ids(base["criteria"])
        ctx.log(f"Applica adesso: la ricerca del filtro trova {len(ids)} email")
    else:
        ids = [int(x) for x in base.get("email_ids") or []]
    if not ids:
        return {"emails": 0}, "nessuna email corrisponde al filtro"
    handlers = {"assign": assign_folder_job, "export": export_selection_job, "adel": archive_delete_job,
                "del": delete_job}
    steps, msgs = [], []
    try:
        for i, a in enumerate(actions, 1):
            params = {**(a.get("params") or {}), "email_ids": ids, "filter": base.get("filter")}
            if a["type"] == "export":
                params["prefix"] = "filtro"
            if a["type"] == "del":
                params["dry_run"] = False
            ctx.params = params
            ctx.log(f"--- azione {i}/{len(actions)}: {LABELS.get(a['type'], a['type'])}")
            ctx.update(message=f"azione {i}/{len(actions)}: {LABELS.get(a['type'], a['type'])}", force=True)
            res, msg = handlers[a["type"]](ctx)
            ctx.log(msg)
            steps.append({"type": a["type"], "result": res, "message": msg})
            msgs.append(f"{i}) {msg}")
    finally:
        ctx.params = base
    return {"emails": len(ids), "steps": steps}, f"{len(ids)} email · " + " · ".join(msgs)


def clean_criteria(c: dict) -> dict:
    keep = ("q", "q_regex", "adv", "date_from", "date_to", "has_attachments", "vfolder")
    out = {k: c.get(k) for k in keep if c.get(k)}
    out["adv"] = [a for a in (c.get("adv") or []) if str(a.get("value", "")).strip()]
    return out


def uses_content(criteria: dict) -> bool:
    if (criteria.get("q") or "").strip():
        return True
    return any(a.get("field") in ("text", "attachments") for a in criteria.get("adv") or [])


def _enqueue_actions(f: dict, ids: list[int]):
    jobs.enqueue("filter_run", {"filter": f["name"], "filter_id": f["id"], "email_ids": ids,
                                "actions": f["actions"] or []})


def apply_pending() -> int:
    """Valuta un lotto di email nuove. Ritorna quante email sono state esaminate."""
    with db.conn() as c:
        if c.execute("SELECT 1 FROM emails WHERE NOT addresses_indexed AND purged_at IS NULL LIMIT 1").fetchone():
            return 0
        if c.execute("SELECT 1 FROM jobs WHERE type IN ('imap_sync','import_path','light') AND status='running' LIMIT 1").fetchone():
            return 0
        flts = c.execute(
            "SELECT * FROM filters WHERE enabled ORDER BY position, id").fetchall()
        if not flts:
            # nessun filtro: le email nuove si segnano come già esaminate (i filtri valgono da quando esistono)
            n = c.execute(
                """UPDATE emails SET filters_applied = true WHERE id IN
                   (SELECT id FROM emails WHERE NOT filters_applied LIMIT 20000)""").rowcount
            c.commit()
            return n
        wait_index = any(uses_content(f["criteria"]) for f in flts)
        cand = [r["id"] for r in c.execute(
            f"""SELECT e.id FROM emails e WHERE NOT e.filters_applied
                {"AND NOT EXISTS (SELECT 1 FROM mime_parts p WHERE p.email_id = e.id "
                 "AND p.extract_status IN ('pending','running'))" if wait_index else ""}
                ORDER BY e.id LIMIT {BATCH}""").fetchall()]
        if not cand:
            return 0
        remaining = set(cand)
        for f in flts:
            if not remaining:
                break
            where, args = build_where(f["criteria"] or {})
            args["_cand"] = sorted(remaining)
            matched = [r["id"] for r in c.execute(
                f"SELECT e.id FROM emails e WHERE {where} AND e.id = ANY(%(_cand)s)", args).fetchall()]
            if not matched:
                continue
            remaining.difference_update(matched)
            c.execute("UPDATE filters SET matched_total = matched_total + %s, last_matched_at = now() WHERE id=%s",
                      (len(matched), f["id"]))
            if f["actions"]:
                _enqueue_actions(f, sorted(matched))
        c.execute("UPDATE emails SET filters_applied = true WHERE id = ANY(%s)", (cand,))
        c.commit()
        return len(cand)


def filters_loop():
    while True:
        try:
            n = apply_pending()
            if n:
                log.info("filtri: esaminate %s email nuove", n)
                continue  # c'è altro da fare: subito il lotto successivo
        except Exception:  # noqa: BLE001
            log.exception("filtri")
        time.sleep(15)


def describe(criteria: dict) -> str:
    """Riassunto leggibile dei criteri."""
    names = {"from": "Da", "to": "A", "cc": "CC", "bcc": "CCN", "subject": "Oggetto", "text": "Testo",
             "attachments": "Allegati", "folder": "Cartella"}
    parts = []
    if criteria.get("q"):
        parts.append(f'ovunque "{criteria["q"]}"')
    for i, a in enumerate(criteria.get("adv") or []):
        s = f'{names.get(a.get("field"), a.get("field"))} {"non contiene" if a.get("not") else "contiene"} "{a.get("value")}"'
        if i:
            s = ("O " if str(a.get("op")).upper() == "OR" else "E ") + s
        parts.append(s)
    if criteria.get("date_from") or criteria.get("date_to"):
        parts.append(f'date {criteria.get("date_from") or "…"} → {criteria.get("date_to") or "…"}')
    if criteria.get("has_attachments"):
        parts.append("con allegati")
    if criteria.get("vfolder"):
        parts.append(f'cartella {criteria["vfolder"]}')
    return " · ".join(parts) or "tutte le email"


def jsonb(v):
    return Jsonb(v)
