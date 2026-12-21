"""One row per message, role and distinct mailbox. Background catch-up for old archives."""
import csv
import io
import logging
import time
from email.utils import getaddresses

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from . import db

router=APIRouter()


def batch():
    with db.conn() as c,c.cursor() as cur:
        # Serialize the count rebuild and incremental additions for this database.
        if not cur.execute("SELECT pg_try_advisory_xact_lock(749246) AS locked").fetchone()["locked"]:
            return False
        rows=cur.execute("""SELECT id,from_addr,to_addrs,cc_addrs,bcc_addrs FROM emails
            WHERE NOT addresses_indexed AND purged_at IS NULL ORDER BY id LIMIT 250 FOR UPDATE SKIP LOCKED""").fetchall()
        if not rows:
            cur.execute("DELETE FROM address_dirty")
            if cur.rowcount:
                cur.execute("DELETE FROM address_counts")
                cur.execute("""INSERT INTO address_counts(role,domains,value,domain,n)
                    SELECT coalesce(a.role,'all'),GROUPING(a.address)=1,coalesce(a.address,a.domain),a.domain,
                      count(DISTINCT email_id)
                    FROM address_book a JOIN emails e ON e.id=a.email_id WHERE e.purged_at IS NULL
                    GROUP BY GROUPING SETS ((a.role,a.address,a.domain),(a.address,a.domain),(a.role,a.domain),(a.domain))""")
            return False
        entries=set()
        for row in rows:
            for role,fields in (("sender",["from_addr"]),("recipient",["to_addrs","cc_addrs","bcc_addrs"])):
                for _,address in getaddresses([row[f] or "" for f in fields]):
                    address=address.strip().lower()
                    local,sep,domain=address.rpartition("@")
                    if local and sep and domain and len(address)<=320 and not any(x.isspace() for x in address):
                        entries.add((row["id"],role,address,domain))
        if entries:
            # A locked email is processed once, with all its addresses in one batch.
            # Count an email only once even if two recipients share a domain.
            cur.execute("""WITH added AS (
                    INSERT INTO address_book(email_id,role,address,domain)
                    SELECT * FROM unnest(%s::bigint[],%s::text[],%s::text[],%s::text[])
                    ON CONFLICT DO NOTHING RETURNING email_id,role,address,domain
                )
                INSERT INTO address_counts(role,domains,value,domain,n)
                SELECT coalesce(role,'all'),GROUPING(address)=1,coalesce(address,domain),domain,
                       count(DISTINCT email_id)
                FROM added
                GROUP BY GROUPING SETS ((role,address,domain),(address,domain),(role,domain),(domain))
                ON CONFLICT(role,domains,value) DO UPDATE SET n=address_counts.n+excluded.n""",
                tuple(map(list,zip(*entries))))
        cur.execute("UPDATE emails SET addresses_indexed=true WHERE id=ANY(%s)",([r["id"] for r in rows],))
    return True


def loop():
    while True:
        try:
            if batch():
                continue
        except Exception:
            logging.exception("Address indexing")
        time.sleep(5)


@router.get("/api/addresses")
def addresses(role:str="all",domains:bool=False,domain:str="",q:str="",sort:str="n",desc:bool=True,
              page:int=1,download:bool=False):
    if role not in ("all","sender","recipient") or sort not in ("n","value"):
        raise HTTPException(400)
    filters=["role=%s","domains=%s"]
    args=[role,domains]
    if domain:
        filters.append("domain=%s")
        args.append(domain.lower())
    if q:
        filters.append("strpos(value,lower(%s))>0")
        args.append(q)
    sql=f"""SELECT value,n FROM address_counts WHERE {" AND ".join(filters)}
        ORDER BY {sort} {"DESC" if desc else "ASC"},value"""
    if download:
        def output():
            buf=io.StringIO()
            writer=csv.writer(buf)
            writer.writerow(["Dominio" if domains else "Indirizzo","Email"])
            with db.conn() as c,c.cursor(name="download") as cur:
                cur.execute(sql,args)
                for r in cur:
                    v=r["value"]
                    writer.writerow(["'"+v if v.startswith(("=","+","-","@")) else v,r["n"]])
                    if buf.tell()>65536:
                        yield buf.getvalue()
                        buf.seek(0)
                        buf.truncate()
                yield buf.getvalue()
        return StreamingResponse(output(),media_type="text/csv",headers={"Content-Disposition":"attachment; filename=indirizzi.csv"})
    with db.conn() as c:
        rows=c.execute(sql+" LIMIT 101 OFFSET %s",args+[max(0,page-1)*100]).fetchall()
        totals=c.execute("""SELECT count(*) AS total,count(*) FILTER (WHERE NOT addresses_indexed) AS pending
            FROM emails WHERE purged_at IS NULL""").fetchone()
    return dict(items=rows[:100],more=len(rows)>100,**totals)
