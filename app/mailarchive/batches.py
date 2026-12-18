"""One set of new messages per job, first matching rule wins."""
import hashlib
import json
import logging
import time
from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from . import db, jobs, filters
from .search import build_where

router=APIRouter()
SOURCES=("import_path","imap_sync")


def stage(ctx, result, summary):
    if ctx.job["type"] not in SOURCES or not result.get("new"):
        return False
    with db.conn() as c:
        rules=c.execute("SELECT id,position,name,criteria,actions FROM filters WHERE enabled ORDER BY position,id").fetchall()
        if not any(r["actions"] for r in rules):
            c.execute("UPDATE emails SET filters_applied=true WHERE intake=%s",(ctx.id,))
            return False
        auto=ctx.params.get("scheduled") and ctx.params.get("auto_filters") and not result.get("errors")
        c.execute("""UPDATE jobs SET status=%s,result=%s,message=%s WHERE id=%s""",
            ("filter_pending" if auto else "waiting",Jsonb(result),summary,ctx.id))
    return True


def plan(c,jid):
    rules=c.execute("SELECT id,position,name,criteria,actions FROM filters WHERE enabled ORDER BY position,id").fetchall()
    if any(filters.uses_content(r["criteria"]) for r in rules):
        if c.execute("""SELECT 1 FROM mime_parts p JOIN emails e ON e.id=p.email_id
            WHERE e.intake=%s AND p.extract_status IN ('pending','running') LIMIT 1""",(jid,)).fetchone():
            raise HTTPException(409,"Indicizzazione in corso, riprova al termine")
    if c.execute("SELECT 1 FROM emails WHERE intake=%s AND NOT addresses_indexed AND purged_at IS NULL LIMIT 1",(jid,)).fetchone():
        raise HTTPException(409,"Indicizzazione indirizzi in corso")
    used=set()
    groups=[]
    for rule in rules:
        where,params=build_where(rule["criteria"])
        params["batch"]=jid
        ids=[r["id"] for r in c.execute(f"SELECT e.id FROM emails e WHERE e.intake=%(batch)s AND {where} ORDER BY e.id",params)
             if r["id"] not in used]
        used.update(ids)
        groups.append(dict(rule=rule,ids=ids))
    digest=hashlib.sha256(json.dumps(groups,sort_keys=True).encode()).hexdigest()
    return groups,digest


def decide(jid,mode,token=None):
    with db.conn() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        status="filter_pending" if mode=="automatic" else "waiting"
        job=c.execute("SELECT * FROM jobs WHERE id=%s AND status=%s FOR UPDATE",(jid,status)).fetchone()
        if not job:
            raise HTTPException(409,"Attività non più in attesa")
        if mode=="automatic":
            a=c.execute("SELECT enabled,auto_filters,sync_minutes FROM accounts WHERE id=%s",(job["params"]["account_id"],)).fetchone()
            if not a or not all(a.values()):
                c.execute("UPDATE jobs SET status='waiting' WHERE id=%s",(jid,))
                return
        if mode!="skip":
            groups,digest=plan(c,jid)
            if mode=="preview":
                return dict(token=digest,items=[dict(name=g["rule"]["name"],count=len(g["ids"]),
                            actions=g["rule"]["actions"]) for g in groups])
            if mode!="automatic" and token!=digest:
                raise HTTPException(409,"Risultati o filtri cambiati. Ripeti l’anteprima.")
            for group in groups:
                ids,r=group["ids"],group["rule"]
                if not ids:
                    continue
                c.execute("UPDATE filters SET matched_total=matched_total+%s,last_matched_at=now() WHERE id=%s",(len(ids),r["id"]))
                if r["actions"]:
                    actions=filters.validate_actions(r["actions"])
                    c.execute("INSERT INTO jobs(type,params) VALUES('filter_run',%s)",
                              (Jsonb(dict(filter=r["name"],filter_id=r["id"],email_ids=ids,actions=actions,source=jid)),))
        c.execute("UPDATE emails SET filters_applied=true WHERE intake=%s",(jid,))
        c.execute("UPDATE jobs SET status='done',finished_at=now(),message=message||%s WHERE id=%s",
                  (" · senza filtri" if mode=="skip" else " · filtri elaborati",jid))
    return {"ok":True}


@router.post("/api/jobs/{jid}/filters/{mode}")
def dispatch(jid:int,mode:str,data:dict):
    if mode not in ("preview","apply","skip"):
        raise HTTPException(404)
    return decide(jid,mode,data.get("token"))


def loop():
    while True:
        try:
            with db.conn() as c:
                queue=c.execute("SELECT id FROM jobs WHERE status='filter_pending' ORDER BY id").fetchall()
            for item in queue:
                try:
                    decide(item["id"],"automatic")
                except HTTPException as e:
                    if e.status_code!=409:
                        raise
                except Exception:
                    logging.exception("Filtri automatici")
                    with db.conn() as c:
                        c.execute("UPDATE jobs SET status='waiting',message='Verifica i filtri' WHERE id=%s AND status='filter_pending'",(item["id"],))
        except Exception:
            logging.exception("Pianificazione filtri")
        time.sleep(5)


@router.post("/api/jobs/{jid}/pause")
def pause(jid:int,data:dict):
    with db.conn() as c:
        if not c.execute("""UPDATE jobs SET pause_requested=%s WHERE id=%s AND status IN ('running','paused')
                AND type IN ('import_path','imap_sync','light','import_archive') RETURNING id""",
                (data.get("pause") is True,jid)).fetchone():
            raise HTTPException(409,"Attività non sospendibile")
    return {"ok":True}
