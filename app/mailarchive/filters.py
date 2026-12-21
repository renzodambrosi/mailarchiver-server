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

from .diagnostics import tr
from . import db, jobs
from .search import build_where

log = logging.getLogger(__name__)

ACTIONS = ("none", "assign", "export", "adel", "del")
BATCH = 2000
MAX_ACTIONS = 10
LABELS = {"assign": "Assegna a cartella", "export": "Esporta in un file", "adel": "Elimina dall'archivio locale",
          "del": "Elimina dal server IMAP"}


def validate_action(action: str, params: dict | None, connection=None) -> dict:
    p = dict(params or {})
    if action not in ACTIONS:
        raise ValueError("azione non valida")
    if action == "none":
        return {}
    if action == "assign":
        from .archive import norm_folder

        return {"folder": norm_folder(p.get("folder", "")), "exclusive": bool(p.get("exclusive"))}
    if action == "export":
        if p.get("format") not in ("mbox","tgz","mbox.gz","eml-folders","mbox-folders"):
            raise ValueError("formato non valido")
        return {"format": p["format"]}
    if action == "adel":
        return {"mode": "full" if p.get("mode") == "full" else "purge"}
    if action == "del":
        from contextlib import nullcontext
        with (nullcontext(connection) if connection is not None else db.conn()) as c:
            if not c.execute("SELECT 1 FROM accounts WHERE id=%s", (int(p.get("account_id") or 0),)).fetchone():
                raise ValueError("account IMAP non valido")
        if p.get("mode") not in ("trash", "permanent"):
            raise ValueError("modalità non valida")
        return {"account_id": int(p["account_id"]), "mode": p["mode"], "delete_local": bool(p.get("delete_local"))}
    return p


def is_terminal(a: dict) -> bool:
    """Azione che elimina le email dall'archivio: dopo non ne possono seguire altre."""
    return a["type"] == "adel" or (a["type"] == "del" and bool((a.get("params") or {}).get("delete_local")))


def validate_actions(actions: list, connection=None) -> list:
    out = []
    if len(actions) > MAX_ACTIONS:
        raise ValueError(f"al massimo {MAX_ACTIONS} azioni per filtro")
    for a in actions:
        t = a.get("type")
        if t == "none" or t not in ACTIONS:
            raise ValueError("azione non valida")
        if out and is_terminal(out[-1]):
            raise ValueError("dopo un'azione che elimina le email dall'archivio non si possono aggiungere altre azioni")
        out.append({"type": t, "params": validate_action(t, a.get("params"),connection)})
    return out


def action_detail(a: dict, accnames: dict) -> str:
    p = a.get("params") or {}
    if a["type"] == "assign":
        return p.get("folder", "") + (tr(" (solo questa)") if p.get("exclusive") else "")
    if a["type"] == "export":
        fmt=p.get("format","")
        return {"mbox":"Mbox","mbox.gz":"Mbox gzip","tgz":"EML (TAR.GZ)",
                "eml-folders":tr("EML per cartella (ZIP)"),
                "mbox-folders":tr("Mbox per cartella (ZIP)")}.get(fmt,fmt)
    if a["type"] == "adel":
        return tr("completa" if p.get("mode") == "full" else "solo dati (cestino locale)")
    if a["type"] == "del":
        return (f'{accnames.get(p.get("account_id"), "?")} · '
                + tr("definitiva" if p.get("mode") == "permanent" else "cestino del server")
                + (tr(" · anche dall'archivio locale") if p.get("delete_local") else ""))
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
    keep = ("q", "q_regex", "legacy_search", "adv", "date_from", "date_to", "has_attachments", "same_attachment", "vfolder")
    out = {k: c.get(k) for k in keep if c.get(k)}
    out["adv"] = [a for a in (c.get("adv") or []) if str(a.get("value", "")).strip()]
    return out


def uses_content(criteria: dict) -> bool:
    if (criteria.get("q") or "").strip():
        return True
    return any(a.get("field") in ("text", "attachments") for a in criteria.get("adv") or [])


def describe(criteria: dict) -> str:
    """Riassunto leggibile dei criteri."""
    names = {"from": "Da", "to": "A", "cc": "CC", "bcc": "CCN", "subject": "Oggetto", "text": "Testo",
             "attachments": "Allegati", "folder": "Cartella"}
    parts = []
    if criteria.get("q"):
        parts.append(tr('ovunque "{}"').format(criteria["q"]))
    for i, a in enumerate(criteria.get("adv") or []):
        s = f'{tr(names.get(a.get("field"), a.get("field")))} {tr("non contiene" if a.get("not") else "contiene")} "{a.get("value")}"'
        if i:
            s = tr("O " if str(a.get("op")).upper() == "OR" else "E ") + s
        parts.append(s)
    if criteria.get("date_from") or criteria.get("date_to"):
        parts.append(tr("date {} → {}").format(criteria.get("date_from") or "…", criteria.get("date_to") or "…"))
    if criteria.get("same_attachment"):
        parts.append(tr("stesso allegato"))
    if criteria.get("has_attachments"):
        parts.append(tr("con allegati"))
    if criteria.get("vfolder"):
        parts.append(tr("cartella {}").format(criteria["vfolder"]))
    return " · ".join(parts) or tr("tutte le email")


def jsonb(v):
    return Jsonb(v)
