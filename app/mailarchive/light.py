"""Read-only import of Mail Archiver Light snapshots, one message at a time."""
import os
import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import zlib
from datetime import datetime,timezone

from nacl.secret import SecretBox
from psycopg.types.json import Jsonb
from . import db,store,portable
from .config import settings
from .util import encrypt,decrypt

MAX=min(950,max(1,int(os.getenv("MAX_LIGHT_MESSAGE_MB","900"))))*1024*1024


def timestamp(n):
    return datetime.fromtimestamp(n,timezone.utc) if n is not None else None


def inflate(b):
    z=zlib.decompressobj()
    out=z.decompress(b,MAX+1)
    if not z.eof or len(out)>MAX:
        raise ValueError("Dati compressi non validi o oltre MAX_LIGHT_MESSAGE_MB")
    return out


def rebuild(src,e):
    if not 0<=e["raw_size"]<=MAX:
        raise ValueError("EML oltre MAX_LIGHT_MESSAGE_MB")
    raw=bytearray()
    skel=inflate(e["skel"])
    pos=0
    for seg in json.loads(e["segs"] or "[]"):
        offset=seg["o"]
        width=seg["l"]
        if not pos<=offset<=len(skel) or not 1<=width<=MAX:
            raise ValueError("Segmento non valido")
        raw.extend(skel[pos:offset])
        pos=offset
        sep=seg["e"].encode()
        suffix=seg["s"].encode()
        size=src.execute("SELECT length(data) FROM blobs WHERE sha256=?",(seg["h"],)).fetchone()[0]
        n=4*((size+2)//3)
        if len(sep)>2 or len(raw)+n+len(sep)*max(0,(n-1)//width)+len(suffix)+len(skel)-pos>e["raw_size"]:
            raise ValueError("Allegato troppo grande")
        # Work on multiples of three bytes to avoid padding across chunk boundaries.
        column=0
        chunk=3*1024*1024
        for start in range(0,size,chunk):
            block=src.execute("SELECT substr(data,?,?) FROM blobs WHERE sha256=?",(start+1,chunk,seg["h"])).fetchone()[0]
            enc=base64.b64encode(block)
            index=0
            while index<len(enc):
                if column==width:
                    raw.extend(sep)
                    column=0
                count=min(width-column,len(enc)-index)
                raw.extend(enc[index:index+count])
                column+=count
                index+=count
        raw.extend(suffix)
    raw.extend(skel[pos:])
    if len(raw)!=e["raw_size"] or hashlib.sha256(raw).hexdigest()!=e["raw_sha256"]:
        raise ValueError(f"Verifica SHA-256 fallita per il messaggio {e['id']}")
    return bytes(raw)


def unseal(value,box):
    if not value or not box:
        return None
    if not value.startswith("sb1:"):
        raise ValueError("Le credenziali Windows richiedono il profilo originale")
    try:
        return box.decrypt(base64.b64decode(value[4:],validate=True)).decode()
    except Exception:
        raise ValueError("credentials.key errata o credenziali non valide") from None


def setup(src,c,box,certs=None,password=None):
    from . import vault
    secrets=None
    if password:
        row=src.execute("SELECT value FROM meta WHERE key=?",(vault.NAME,)).fetchone()
        if not row:
            raise ValueError("Archivio senza credenziali portabili")
        secrets=vault.unpack(row[0],password)
    ids={}
    missing=0
    for row in src.execute("SELECT * FROM accounts"):
        a=dict(row)
        entry=vault.match(a,secrets) if secrets is not None else {}
        pwd=entry.get("password") or unseal(a["secret_enc"],box)
        tok=entry.get("oauth") or unseal(a["oauth_enc"],box)
        secret={"password":pwd} if pwd else {}
        if a["auth_type"]=="external":
            from .connections import load_certificate
            import ssl
            name=(a.get("cert_path") or "").replace(chr(92),"/").split("/")[-1]
            cert=entry.get("p12") or unseal(a.get("certificate_enc"),box) or (certs or {}).get(name)
            if cert:
                secret["p12"]=cert
                load_certificate(ssl.create_default_context(),secret)
            else:
                secret={}
        if not secret and not tok:
            missing+=1
        # Do not silently redirect secrets to a different pre-existing account.
        saved=c.execute("""INSERT INTO accounts(name,provider,host,port,use_ssl,username,auth_type,secret_enc,
          oauth_enc,folders_exclude,enabled,tls_verify,last_sync_at)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,false,%s,%s)
          ON CONFLICT(name) DO NOTHING RETURNING id""",
          (a["name"],a["provider"],a["host"],a["port"],bool(a["use_ssl"]),a["username"],a["auth_type"],
           encrypt(secret) if secret else None,encrypt(json.loads(tok)) if tok else None,
           a["folders_exclude"],bool(a["tls_verify"]),timestamp(a["last_sync_at"]))).fetchone()
        if saved:
            for field in ("last_sync_at","sync_cursor","takeout_at"):
                a[field]=timestamp(a.get(field))
            portable.restore_automation(c,saved["id"],a)
        if not saved:
            saved=c.execute("SELECT id FROM accounts WHERE name=%s AND host=%s AND username=%s",
                            (a["name"],a["host"],a["username"])).fetchone()
            if not saved:
                raise ValueError("Conflitto account: "+a["name"])
            if secret or tok:
                c.execute("UPDATE accounts SET secret_enc=coalesce(%s,secret_enc),oauth_enc=coalesce(%s,oauth_enc) WHERE id=%s",
                          (encrypt(secret) if secret else None,encrypt(json.loads(tok)) if tok else None,saved["id"]))
        ids[a["id"]]=saved["id"]
    for row in src.execute("SELECT * FROM folders"):
        c.execute("INSERT INTO folders(path) VALUES(%s) ON CONFLICT DO NOTHING",(row["path"],))
    for row in src.execute("SELECT * FROM folder_moves"):
        c.execute("INSERT INTO folder_moves(src,dst) VALUES(%s,%s) ON CONFLICT DO NOTHING",(row["src"],row["dst"]))
    return ids,missing


def message(src,cur,e,ids):
    locs=[]
    for row in src.execute("SELECT * FROM email_locations WHERE email_id=?",(e["id"],)):
        loc=dict(row)
        loc["account_id"]=ids.get(loc["account_id"])
        loc["internal_date"]=timestamp(loc["internal_date"])
        locs.append(loc)
    if e["purged_at"]:
        cur.execute("""INSERT INTO emails(raw_sha256,raw_size,message_id,msgid_norm,date,subject,from_addr,to_addrs,
          cc_addrs,bcc_addrs,preview,purged_headers,purged_at,seen,flagged,filters_applied,imported_at,tsv)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true,%s,safe_tsv(%s))
          ON CONFLICT DO NOTHING RETURNING id""",
          (e["raw_sha256"],e["raw_size"],e["message_id"],e["msgid_norm"],timestamp(e["date"]),e["subject"],
           e["from_addr"],e["to_addrs"],e["cc_addrs"],e["bcc_addrs"],e["preview"],
           inflate(e["purged_headers"]) if e["purged_headers"] else None,timestamp(e["purged_at"]),
           bool(e["seen"]),bool(e["flagged"]),timestamp(e["imported_at"]),e["subject"]+" "+e["from_addr"]))
        new=cur.fetchone()
        if new:
            store.add_locations(cur,new["id"],locs)
        return bool(new)
    raw=rebuild(src,e)
    extracted={}
    for part in src.execute("SELECT * FROM parts WHERE email_id=? AND is_body=0 AND extract_status IN ('done','skipped','error','pending','running')",(e["id"],)):
        part=dict(part)
        extracted[part["path"]]={"text":part["text_content"],"method":part["extract_method"],
                                  "status":"pending" if part["extract_status"]=="running" else part["extract_status"],
                                  "error":part.get("extract_error"),"at":timestamp(part.get("extracted_at")),
                                  "ocr":part["ocr"],"lang":part["text_lang"]}
    mid,new=store.store_message(cur,raw,locs,timestamp(e["date"]),extracted,e,by_hash=True)
    if new:
        for path,info in extracted.items():
            if info["error"] or info["at"]:
                cur.execute("""UPDATE mime_parts SET extract_error=%s,extracted_at=%s
                    WHERE email_id=%s AND path=%s AND extract_method IS DISTINCT FROM 'body'""",
                    (info["error"],info["at"],mid,path))
        cur.execute("UPDATE emails SET imported_at=%s,filters_applied=true,date=coalesce(%s,date) WHERE id=%s",
                    (timestamp(e["imported_at"]),timestamp(e["date"]),mid))
    for loc in locs:
        if loc["remote_deleted_at"]:
            cur.execute("""UPDATE email_locations SET remote_deleted_at=%s WHERE email_id=%s AND account_id=%s
               AND folder=%s AND uid=%s""",(timestamp(loc["remote_deleted_at"]),mid,loc["account_id"],loc["folder"],loc["uid"]))
    return new


def migrate(ctx):
    path=Path(ctx.params["path"])
    ticket=Path(settings.data_dir)/ctx.params["ticket"]
    info={}
    certs={}
    box=None
    if ticket.is_file():
        try:
            info=decrypt(ticket.read_text())
            certs=info.get("certs",{})
            if info.get("key"):
                box=SecretBox(base64.b64decode(info["key"],validate=True))
        finally:
            ticket.unlink()
    src=sqlite3.connect(path.resolve().as_uri()+"?mode=ro&immutable=1",uri=True)
    src.row_factory=sqlite3.Row
    try:
        src.execute("PRAGMA trusted_schema=OFF")
        src.execute("PRAGMA query_only=ON")
        src.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,MAX)
        for table in ("emails","accounts","parts","blobs","email_locations","folders","folder_moves","filters","account_folders"):
            if not src.execute("SELECT 1 FROM sqlite_schema WHERE name=? AND type='table' AND sql LIKE 'CREATE TABLE%'",(table,)).fetchone():
                raise ValueError("Backup Light non valido: "+table)
        total=src.execute("SELECT count(*) FROM emails").fetchone()[0]
        added=done=0
        with db.conn() as c,c.cursor() as cur:
            ids,missing=setup(src,c,box,certs,info.get("password"))
            history(src,c,ctx)
            for row in src.execute("SELECT * FROM emails ORDER BY id"):
                added+=int(message(src,cur,dict(row),ids))
                done+=1
                ctx.messages=done
                ctx.bytes+=row["raw_size"]
                ctx.update(done,total,"Importazione Light e verifica SHA-256")
                if done%100==0:
                    c.commit()
            for row in src.execute("SELECT * FROM account_folders"):
                cur.execute("""INSERT INTO account_folders(account_id,name,uidvalidity,last_uid)
                  VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                  (ids[row["account_id"]],row["name"],row["uidvalidity"],row["last_uid"]))
            has_meta=src.execute("SELECT 1 FROM sqlite_schema WHERE name='meta' AND type='table'").fetchone()
            modern=has_meta and src.execute("SELECT 1 FROM meta WHERE key='boolean_filters' AND value='1'").fetchone()
            for f in src.execute("SELECT * FROM filters ORDER BY position"):
                criteria=json.loads(f["criteria"])
                if not modern:
                    criteria["legacy_search"]=True
                actions=json.loads(f["actions"])
                for act in actions:
                    p=act.get("params",{})
                    if "account_id" in p:
                        p["account_id"]=ids.get(p["account_id"])
                cur.execute("""INSERT INTO filters(name,position,enabled,criteria,actions,matched_total,last_matched_at,created_at)
                  SELECT %s,%s,false,%s,%s,%s,%s,coalesce(%s,now()) WHERE NOT EXISTS (SELECT 1 FROM filters WHERE name=%s)""",
                  (f["name"],f["position"],Jsonb(criteria),Jsonb(actions),f["matched_total"],timestamp(dict(f).get("last_matched_at")),timestamp(dict(f).get("created_at")),f["name"]))
        return {"new":added,"duplicates":done-added,"accounts":len(ids),"missing":missing},(
            f"{done} messaggi, {added} nuovi. Account e filtri importati disattivati. Account senza credenziali: {missing}")
    finally:
        src.close()


def history(src,c,ctx):
    tables={r[0] for r in src.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    if "jobs" in tables:
        for i,row in enumerate(src.execute("""SELECT type,status,progress,total,message,log,created_at,started_at,finished_at,id
                FROM jobs WHERE status IN ('done','cancelled','error')""")):
            if i%100==0:
                ctx.check_cancel()
            key=hashlib.sha256(json.dumps(tuple(row),ensure_ascii=False).encode()).hexdigest()
            c.execute("""INSERT INTO jobs(type,status,progress,total,message,log,created_at,started_at,finished_at,light_history_key)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
               (*row[:5],(row["log"] or "")[-200000:],*(timestamp(t) for t in row[6:9]),key))
    if "imap_folders" in tables:
        for row in src.execute("SELECT name FROM imap_folders"):
            c.execute("INSERT INTO imap_folders(name) VALUES(%s) ON CONFLICT DO NOTHING",(row[0],))
