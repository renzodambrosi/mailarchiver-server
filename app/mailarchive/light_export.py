"""Portable SQLite snapshot for Light 1.2.26. No server keys or credentials."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import uuid
import zlib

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


def metadata(c,out):
    write=insert(out,"accounts","""id name provider host port use_ssl tls_verify username auth_type
        folders_exclude enabled created_at starttls sync_minutes sync_range retention_mode
        retention_days retention_scope sync_cursor auto_filters last_sync_at""")
    ranges={v:k for k,v in RANGES.items()}
    for a in c.execute("""SELECT id,name,provider,host,port,use_ssl,tls_verify,username,auth_type,
            folders_exclude,created_at,plain_imap,sync_minutes,sync_days,retention_mode,
            retention_days,retention_scope,sync_cursor,auto_filters,last_sync_at FROM accounts"""):
        write(dict(a,enabled=False,starttls=not (a["plain_imap"] or a["use_ssl"]),sync_range=ranges[a["sync_days"]]))
    for table,cols in (("folders","path created_at"),("folder_moves","src dst created_at"),
                       ("imap_folders","name"),("account_folders","account_id name uidvalidity last_uid"),
                       ("filters","id name position enabled criteria actions matched_total last_matched_at created_at")):
        write=insert(out,table,cols)
        for row in c.execute("SELECT "+",".join(cols.split())+" FROM "+table):
            if table=="filters":
                row["enabled"]=False
                for action in row["actions"]:
                    if action["type"]=="export" and action["params"].get("format")=="tgz":
                        action["params"]["format"]="eml-folders"
            write(row)


def copy_archive(c,out,ctx):
    metadata(c,out)
    put=insert(out,"emails","""id raw_sha256 raw_size skel message_id msgid_norm date date_header subject from_addr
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
            e.update(filters_applied=True,skel=None)
            if e["purged_at"]:
                e["purged_headers"]=zlib.compress(e["purged_headers"] or b"")
            else:
                raw=store.load_raw(cur,eid)
                if hashlib.sha256(raw).hexdigest()!=e["raw_sha256"]:
                    raise ValueError(f"Verifica SHA-256 fallita per il messaggio {eid}")
                e["skel"]=zlib.compress(raw,3)
                ctx.bytes+=len(raw)
                del raw
            put(e)
            header=" ".join(e[k] for k in ("subject","from_addr","to_addrs","cc_addrs","bcc_addrs","attachments"))
            out.execute("INSERT INTO body_fts(rowid,hdr,body) VALUES(?,?,?)",(eid,header,e["body_text"]))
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
                if out.execute("PRAGMA quick_check").fetchone()[0]!="ok":
                    raise ValueError("Backup non valido")
            finally:
                out.close()
        tmp.replace(folder/name)
    finally:
        tmp.unlink(missing_ok=True)
    return dict(file=name,emails=count),f"creato {name}: {count} email"
