"""Portable, inert job descriptions. Never move absolute paths, tickets or cleanup requests."""
import hashlib
import json
from psycopg.types.json import Jsonb


def describe(row):
    params=row["params"] or {}
    kind=params.get("original_type",row["type"]) if row["type"]=="light_pending" else row["type"]
    fields={
        "imap_sync":("account_id","date_from","date_to","full"),
        "import_path":("vfolder","explicit_vfolder","cache_stream"),
    }.get(kind,())
    clean={k:params[k] for k in fields if params.get(k) is not None}
    clean["original_status"]=params.get("original_status",row["status"])
    if kind=="import_path":
        state=row.get("resume_state") or params.get("light_resume") or params.get("resume") or {}
        if state.get("offset") and state.get("chain") and state.get("stamp") and not state.get("cache"):
            clean["resume"]={k:state[k] for k in ("stamp","count","offset","chain")}
    return kind,clean


def save(tar,c,ctx,add,dump,accounts):
    with c.cursor(name="pending_history") as jobs:
        jobs.execute("""SELECT id,type,status,params,resume_state,progress,total,message,created_at,started_at
            FROM jobs WHERE status NOT IN ('done','cancelled','error') AND id<>%s ORDER BY id""",(ctx.id,))
        for row in jobs:
            ctx.check_cancel()
            kind,params=describe(row)
            if "account_id" in params:
                params["account"]=accounts.get(params.pop("account_id"))
            item={k:row[k] for k in ("id","message","progress","total","created_at","started_at")}
            item.update(type=kind,params=params)
            name="pending/"+str(row["id"])
            add(tar,name+".json",dump(item))
            if kind in ("import_path","imap_sync","deposit"):
                with c.cursor(name="pending_members") as members:
                    members.execute("SELECT raw_sha256 FROM emails WHERE intake=%s AND purged_at IS NULL",(row["id"],))
                    i=0
                    while group:=members.fetchmany(500):
                        ctx.check_cancel()
                        add(tar,f"{name}/{i}.json",dump([m["raw_sha256"] for m in group]))
                        i+=1


def restore(c,member,data,mapping,accounts):
    parts=member.split("/")
    if len(parts)==2:
        item=json.loads(data)
        key=hashlib.sha256(b"native-pending:"+data).hexdigest()
        kind,params=describe(dict(item,status="held"))
        params.pop("account_id",None)
        aid=accounts.get(item["params"].get("account"))
        if kind=="imap_sync" and aid:
            params["account_id"]=aid
        params["original_type"]=kind
        job=c.execute("""INSERT INTO jobs(type,status,params,progress,total,message,created_at,started_at,light_history_key)
               VALUES('light_pending','held',%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT DO NOTHING RETURNING id""",
               (Jsonb(params),item["progress"],item["total"],item["message"] or "Backup",
                item["created_at"],item["started_at"],key)).fetchone()
        if job and kind in ("import_path","imap_sync","deposit"):
            mapping[str(item["id"])]=(job["id"],params)
    elif len(parts)==3 and parts[1] in mapping:
        jid,params=mapping[parts[1]]
        count=c.execute("""UPDATE emails SET intake=%s,filters_applied=true
                    WHERE raw_sha256=ANY(%s) AND purged_at IS NULL AND intake IS NULL""",
                    (jid,json.loads(data))).rowcount
        if count and (params["original_status"]=="waiting" or params["original_type"]=="deposit"):
            c.execute("""UPDATE jobs SET status='waiting', result=jsonb_build_object('new',
                coalesce((result->>'new')::bigint,0)+%s::bigint) WHERE id=%s""",(count,jid))
