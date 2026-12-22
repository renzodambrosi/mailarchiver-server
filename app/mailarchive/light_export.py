"""Portable SQLite snapshot for Light 1.6.0. Optional credentials are re-encrypted for an independent Light key."""
from datetime import datetime
import base64
import hashlib
from nacl.secret import SecretBox
from .util import decrypt
from . import mime_store as mime
import json
from pathlib import Path
import uuid
import zlib
import tempfile

import apsw

from . import db, store
from .config import settings
from .portable import RANGES


def scalar(value):
    if isinstance(value,datetime):
        return int(value.timestamp())
    if isinstance(value,(dict,list)):
        return json.dumps(value,ensure_ascii=False)
    return value


def insert(out,table,columns):
    fields=columns.split()
    sql=f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})"
    def put(row):
        out.execute(sql,tuple(scalar(row[k]) for k in fields))
    return put


def rewrap(box,value):
    if not value:
        return None
    data=value if isinstance(value,str) else json.dumps(value)
    return "sb1:"+base64.b64encode(box.encrypt(data.encode())).decode()


def skeleton(raw,out):
    tree=mime.parse(raw)
    if tree.render()!=raw:
        return zlib.compress(raw,3),[]
    blocks=[]
    for node in tree.walk():
        if node.kind!="leaf" or node.cte.lower()!="base64" or len(node.body)<2048:
            continue
        compact=mime.compact_leaf(node.body,node.cte)
        if compact:
            blocks.append((node,*compact))
    if not blocks:
        return zlib.compress(raw,3),[]
    removed={id(node.body):(data,params) for node,data,params in blocks}
    skel=bytearray()
    segments=[]
    for chunk in tree._render_iter():
        if id(chunk) not in removed:
            skel.extend(chunk)
            continue
        data,p=removed[id(chunk)]
        sha=hashlib.sha256(data).hexdigest()
        out.execute("INSERT OR IGNORE INTO blobs(sha256,size,data) VALUES(?,?,?)",(sha,len(data),data))
        segments.append(dict(o=len(skel),h=sha,l=p["ll"],e=p["eol"],s=p["suffix"]))
    return zlib.compress(skel,3),segments


def metadata(c,out,box,keep_filters):
    write=insert(out,"accounts","""id name provider host port use_ssl tls_verify username auth_type secret_enc oauth_enc
        folders_exclude enabled created_at starttls sync_minutes sync_range retention_mode
        retention_days retention_scope sync_cursor takeout_at auto_filters last_sync_at certificate_enc""")
    ranges={v:k for k,v in RANGES.items()}
    for a in c.execute("""SELECT id,name,provider,host,port,use_ssl,tls_verify,username,auth_type,secret_enc,oauth_enc,
            folders_exclude,created_at,plain_imap,sync_minutes,sync_days,retention_mode,
            retention_days,retention_scope,sync_cursor,takeout_at,auto_filters,last_sync_at FROM accounts"""):
        secret=(decrypt(a["secret_enc"]) or {}) if box else {}
        a["secret_enc"]=rewrap(box,secret.get("password"))
        a["certificate_enc"]=rewrap(box,secret.get("p12"))
        a["oauth_enc"]=rewrap(box,decrypt(a["oauth_enc"])) if box else None
        write(dict(a,enabled=False,starttls=not (a["plain_imap"] or a["use_ssl"]),sync_range=ranges[a["sync_days"]]))
    for table,cols in (("smart_folders","name criteria"),("folders","path created_at"),("folder_moves","src dst created_at"),
                       ("imap_folders","name"),("account_folders","account_id name uidvalidity last_uid"),
                       ("filters","id name position enabled criteria actions matched_total last_matched_at created_at")):
        write=insert(out,table,cols)
        for row in c.execute("SELECT "+",".join(cols.split())+" FROM "+table):
            if table=="filters" and not keep_filters:
                row["enabled"]=False
            write(row)


BLOCK=1024**2


def put_large(out,cur,e,put,ctx):
    """Spool one zlib stream, reserve its exact size and fill the SQLite BLOB."""
    digest=hashlib.sha256()
    encoder=zlib.compressobj(3)
    with tempfile.TemporaryFile(dir=settings.work_dir) as spool:
        for block in store.iter_raw(cur,e["id"],bounded=True):
            for start in range(0,len(block),BLOCK):
                ctx.check_cancel()
                piece=memoryview(block)[start:start+BLOCK]
                digest.update(piece)
                spool.write(encoder.compress(piece))
        spool.write(encoder.flush())
        if digest.hexdigest()!=e["raw_sha256"]:
            raise ValueError(f"Verifica SHA-256 fallita per il messaggio {e['id']}")
        size=spool.tell()
        e["skel"]=apsw.zeroblob(size)
        try:
            put(e)
        except apsw.TooBigError as exc:
            raise ValueError(f"SQLite row size limit exceeded for message {e['id']} ({size} bytes)") from exc
        spool.seek(0)
        with out.blob_open("main","emails","skel",e["id"],True) as dest:
            while block:=spool.read(BLOCK):
                ctx.check_cancel()
                dest.write(block)
        ctx.bytes+=e["raw_size"]


def copy_archive(c,out,ctx):
    token=ctx.params.get("ticket")
    if ctx.params.get("portable"):
        from . import vault
        data=vault.pack(c.execute("SELECT * FROM accounts"),decrypt(token))
        out.execute("INSERT INTO meta(key,value) VALUES(?,?)",(vault.NAME,data))
        token=None
    box=SecretBox(base64.b64decode(decrypt(token),validate=True)) if token else None
    metadata(c,out,box,ctx.params.get("keep_filters",False))
    # Closed history is always included. Pending jobs are sanitized separately after the messages.
    history=insert(out,"jobs","id type status progress total message log created_at started_at finished_at")
    with c.cursor(name="light_history") as closed:
        closed.itersize=32
        closed.execute("""SELECT id,type,status,progress,total,message,log,created_at,started_at,finished_at
            FROM jobs WHERE status IN ('done','cancelled','error') ORDER BY id""")
        for record in closed:
            history(record)
            ctx.check_cancel()
    put=insert(out,"emails","""id raw_sha256 raw_size skel segs message_id msgid_norm date date_header subject from_addr
        to_addrs cc_addrs bcc_addrs reply_to in_reply_to references_hdr attachments attachment_count lang preview
        seen flagged imported_at purged_at purged_headers filters_applied""")
    part=insert(out,"parts","""id email_id path content_type charset filename disposition content_id size
        is_attachment is_body extract_status extract_method extract_error text_content text_lang ocr extracted_at""")
    loc=insert(out,"email_locations","""id email_id vfolder source_type source_path account_id folder uidvalidity uid
        internal_date remote_deleted_at hidden created_at""")
    total=c.execute("SELECT count(*) n FROM emails").fetchone()["n"]
    with c.cursor(name="light_messages") as rows,c.cursor() as cur:
        rows.itersize=32
        rows.execute("""SELECT id,raw_sha256,raw_size,message_id,msgid_norm,date,date_header,subject,from_addr,
            to_addrs,cc_addrs,bcc_addrs,reply_to,in_reply_to,references_hdr,attachments,attachment_count,lang,
            preview,seen,flagged,imported_at,purged_at,purged_headers,body_text FROM emails ORDER BY id""")
        for i,e in enumerate(rows,1):
            eid=e["id"]
            e.update(filters_applied=True,skel=None,segs=[])
            if e["purged_at"]:
                e["purged_headers"]=zlib.compress(e["purged_headers"] or b"")
                put(e)
            elif e["raw_size"]>32*1024**2:
                put_large(out,cur,e,put,ctx)
            else:
                raw=store.load_raw(cur,eid)
                if hashlib.sha256(raw).hexdigest()!=e["raw_sha256"]:
                    raise ValueError(f"Verifica SHA-256 fallita per il messaggio {eid}")
                e["skel"],e["segs"]=skeleton(raw,out)
                ctx.bytes+=len(raw)
                del raw
                put(e)
            for sha in {seg["h"] for seg in e["segs"]}:
                out.execute("INSERT INTO email_blobs(email_id,sha256) VALUES(?,?)",(eid,sha))
            header=" ".join(e[k] for k in ("subject","from_addr","to_addrs","cc_addrs","bcc_addrs","attachments"))
            out.execute("INSERT INTO body_fts(rowid,hdr,body) VALUES(?,?,?)",(eid,header,e["body_text"]))
            for link in cur.execute("SELECT original_sha FROM stripped_messages WHERE email_id=%s",(eid,)):
                out.execute("INSERT INTO stripped_messages(email_id,original_sha) VALUES(?,?)",(eid,link["original_sha"]))
            for row in cur.execute("SELECT * FROM email_locations WHERE email_id=%s",(eid,)):
                loc(row)
            for row in cur.execute("""SELECT id,email_id,path,content_type,charset,filename,disposition,content_id,size,
                    is_attachment,extract_status,extract_method,extract_error,text_content,text_lang,ocr,extracted_at
                    FROM mime_parts WHERE email_id=%s AND kind='leaf'""",(eid,)):
                row["is_body"]=row["extract_method"]=="body"
                if row["extract_status"]=="running":
                    row["extract_status"]="pending"
                part(row)
                if not row["is_body"] and row["text_content"]:
                    out.execute("INSERT INTO parts_fts(rowid,text) VALUES(?,?)",(row["id"],row["text_content"]))
            ctx.messages=i
            ctx.update(i,total,f"esportate {i}/{total}")
    if ctx.params.get("pending"):
        pending=insert(out,"jobs","id type status params progress total message log created_at started_at")
        for record in c.execute("""SELECT id,type,status,params,resume_state,progress,total,message,log,created_at,started_at
                FROM jobs WHERE status NOT IN ('done','cancelled','error') AND id<>%s""",(ctx.id,)).fetchall():
            ctx.check_cancel()
            from .pending import describe
            record["type"],record["params"]=describe(record)
            waiting=record["status"]=="waiting" and record["type"] in ("import_path","imap_sync","deposit")
            record["status"]="waiting" if waiting else "held"
            pending(record)
            if record["type"] in ("import_path","imap_sync","deposit"):
                with c.cursor(name="pending_members") as rows:
                    rows.execute("SELECT id FROM emails WHERE intake=%s AND purged_at IS NULL",(record["id"],))
                    out.executemany("INSERT INTO sync_members(job_id,email_id) VALUES(?,?)",
                                    ((record["id"],item["id"]) for item in rows))
                if waiting:
                    out.execute("""UPDATE jobs SET result=json_object('new',(SELECT count(*) FROM sync_members WHERE job_id=?)) WHERE id=?""",
                                (record["id"],record["id"]))
    return total


def export_sqlite(ctx):
    folder=Path(settings.export_dir)
    folder.mkdir(parents=True,exist_ok=True)
    name="mailarchive-light-"+uuid.uuid4().hex+".sqlite"
    tmp=folder/("."+name+".part")
    try:
        with db.conn() as c:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            out=apsw.Connection(str(tmp))
            try:
                out.execute("PRAGMA foreign_keys=ON")
                with out:
                    out.execute(Path(__file__).with_name("light_schema.sql").read_text())
                    count=copy_archive(c,out,ctx)
                if out.execute("PRAGMA integrity_check").fetchone()[0]!="ok":
                    raise ValueError("Backup non valido")
                if out.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("SQLite foreign key check failed")
            finally:
                out.close()
        tmp.replace(folder/name)
    finally:
        tmp.unlink(missing_ok=True)
    return dict(file=name,emails=count),f"creato {name}: {count} email"
