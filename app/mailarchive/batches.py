"""One set of new messages per job, first matching rule wins."""
import hashlib
import json
import logging
import time
from fastapi import APIRouter, HTTPException
from psycopg.types.json import Jsonb
from . import db, jobs, filters
from .diagnostics import tr
from .search import build_where

router=APIRouter()
SOURCES=("import_path","imap_sync")


def stage(ctx, result, summary):
    if ctx.job["type"] not in SOURCES or not (result.get("new") or ctx.params.get("recovered_members")):
        return False
    with db.conn() as c:
        rules=c.execute("SELECT id,position,name,criteria,actions FROM filters WHERE enabled ORDER BY position,id").fetchall()
        if not any(r["actions"] for r in rules):
            c.execute("UPDATE emails SET filters_applied=true WHERE intake=%s",(ctx.id,))
            return False
        auto=ctx.params.get("scheduled") and ctx.params.get("auto_filters") and not result.get("errors")
        if auto:
            c.execute("INSERT INTO batch_work(job_id,snapshot) VALUES(%s,%s)",(ctx.id,Jsonb(rules)))
        c.execute("""UPDATE jobs SET status=%s,result=%s,message=%s WHERE id=%s""",
            ("filter_pending" if auto else "waiting",Jsonb(result),summary,ctx.id))
    return True


def plan(c,jid,rules=None):
    if rules is None:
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
        where,params=build_where(rule["criteria"],c,jid)
        params["batch"]=jid
        ids=[r["id"] for r in c.execute(f"SELECT e.id FROM emails e WHERE e.intake=%(batch)s AND {where} ORDER BY e.id",params)
             if r["id"] not in used]
        used.update(ids)
        groups.append(dict(rule=rule,ids=ids))
    digest=hashlib.sha256(json.dumps(groups,sort_keys=True).encode()).hexdigest()
    return groups,digest


def decide(jid,mode,token=None):
    with db.conn() as c:
        # Skipping needs only the locked job. Let UPDATE follow concurrent
        # indexing changes to the messages instead of aborting the transaction.
        if mode!="skip":
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        status="filter_pending" if mode=="automatic" else "waiting"
        job=c.execute("SELECT * FROM jobs WHERE id=%s AND status=%s FOR UPDATE",(jid,status)).fetchone()
        if not job:
            raise HTTPException(409,"Attività non più in attesa")
        if mode=="automatic":
            if job["type"]=="deposit":
                allowed=deposit_auto(c)
            else:
                a=c.execute("SELECT enabled,auto_filters,sync_minutes FROM accounts WHERE id=%s",(job["params"]["account_id"],)).fetchone()
                allowed=a and all(a.values())
            if not allowed:
                c.execute("UPDATE jobs SET status='waiting' WHERE id=%s",(jid,))
                return
        if mode!="skip":
            snapshot=None
            if mode=="automatic":
                saved=c.execute("SELECT snapshot FROM batch_work WHERE job_id=%s",(jid,)).fetchone()
                if not saved:
                    c.execute("UPDATE jobs SET status='waiting' WHERE id=%s",(jid,))
                    return
                snapshot=saved["snapshot"]
            groups,digest=plan(c,jid,snapshot)
            if mode=="automatic":
                from .protection import options
                amount=sum(len(g["ids"]) for g in groups if any(a["type"] in ("adel","del") for a in g["rule"]["actions"]))
                maximum=options(c)["limit"]
                if amount>maximum:
                    c.execute("UPDATE jobs SET status='waiting',message=%s WHERE id=%s",
                              (f"STOP · {amount} email da cancellare con i filtri, soglia {maximum}. Controlla con Applica filtri oppure alza la soglia in Esporta → Protezione dati e pianificazione",jid))
                    return {"ok":False}
            if mode=="preview":
                names={a["id"]:a["name"] for a in c.execute("SELECT id,name FROM accounts")}
                def describe(action):
                    return dict(type=action["type"],label=tr(filters.LABELS[action["type"]]),
                                detail=filters.action_detail(action,names))
                return dict(token=digest,items=[dict(name=g["rule"]["name"],count=len(g["ids"]),
                            actions=[describe(a) for a in g["rule"]["actions"]]) for g in groups])
            if mode!="automatic" and token!=digest:
                raise HTTPException(409,"Risultati o filtri cambiati. Ripeti l’anteprima.")
            for group in groups:
                if group["ids"]:
                    filters.validate_actions(group["rule"]["actions"])
            c.execute("""INSERT INTO batch_work(job_id,planned) VALUES(%s,%s)
                ON CONFLICT(job_id) DO UPDATE SET planned=excluded.planned""",(jid,Jsonb(groups)))
            c.execute("""UPDATE jobs SET status='queued',pause_requested=false,
                         cancel_requested=false WHERE id=%s""",(jid,))
            return {"ok":True}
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
                    logging.exception("Automatic filters")
                    with db.conn() as c:
                        c.execute("UPDATE jobs SET status='waiting',message='Verifica i filtri' WHERE id=%s AND status='filter_pending'",(item["id"],))
        except Exception:
            logging.exception("Filter scheduling")
        time.sleep(5)


@router.post("/api/jobs/{jid}/pause")
def pause(jid:int,data:dict):
    with db.conn() as c:
        if not c.execute("""UPDATE jobs SET pause_requested=%s WHERE id=%s AND status IN ('running','paused')
                AND type IN ('import_path','imap_sync','light','import_archive','integrity') RETURNING id""",
                (data.get("pause") is True,jid)).fetchone():
            raise HTTPException(409,"Attività non sospendibile")
    return {"ok":True}

def run(ctx):
    """Continue the same job. Never replay intake when actions fail or are cancelled."""
    with db.conn() as c:
        groups=c.execute("SELECT planned FROM batch_work WHERE job_id=%s",(ctx.id,)).fetchone()["planned"]
    result=ctx.job["result"] or {}
    result["filters"]=[]
    for group in groups:
        ids,rule=group["ids"],group["rule"]
        if not ids:
            continue
        ctx.check_cancel()
        with db.conn() as c:
            count=c.execute("SELECT count(*) n FROM emails WHERE intake=%s AND id=ANY(%s) AND purged_at IS NULL",
                            (ctx.id,ids)).fetchone()["n"]
            if count!=len(ids):
                raise ValueError("Risultati o filtri cambiati. Ripeti l’anteprima.")
            c.execute("UPDATE filters SET matched_total=matched_total+%s,last_matched_at=now() WHERE id=%s",
                      (count,rule["id"]))
        ctx.log(f"{rule['name']} · {count}")
        if rule["actions"]:
            ctx.params=dict(filter=rule["name"],filter_id=rule["id"],email_ids=ids,actions=rule["actions"])
            step,message=filters.filter_run_job(ctx)
            result["filters"].append(dict(name=rule["name"],result=step,message=message))
    with db.conn() as c:
        c.execute("UPDATE emails SET filters_applied=true WHERE intake=%s",(ctx.id,))
    return result,(ctx.job["message"] or "Light")+" · filtri elaborati"


def deposit_auto(c):
    return bool(c.execute("SELECT 1 FROM meta WHERE key='deposit_auto' AND value='on'").fetchone())


@router.get("/api/deposit/filters")
def deposit_filters():
    with db.conn() as c:
        return {"enabled":deposit_auto(c)}


@router.post("/api/deposit/filters")
def configure_deposit(data:dict):
    enabled=data.get("enabled") is True
    with db.conn() as c:
        c.execute("""INSERT INTO meta(key,value) VALUES('deposit_auto',%s)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value""",("on" if enabled else "off",))
        if not enabled:
            c.execute("UPDATE jobs SET status='waiting' WHERE type='deposit' AND status='filter_pending'")
    return {"enabled":enabled}
