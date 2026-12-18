"""Light-compatible RE2 matching, with a transaction-local set of matching IDs."""
import uuid
import re2


def compile_regex(value):
    if not isinstance(value,str) or len(value.encode("utf-8"))>2048:
        raise ValueError("Regex non valida o oltre 2048 byte")
    options=re2.Options()
    options.case_sensitive=False
    options.log_errors=False
    try:
        return re2.compile(value,options=options)
    except re2.error as exc:
        raise ValueError("Regex non valida o oltre 2048 byte") from exc


def match_ids(conn, field, value, scope):
    if field not in ("any","text"):
        raise ValueError("Criterio non supportato: "+field)
    pattern=compile_regex(value)
    table="regex_"+uuid.uuid4().hex
    conn.execute(f"CREATE TEMP TABLE {table}(id bigint PRIMARY KEY) ON COMMIT DROP")
    fields="e.body_text" if field=="text" else "e.subject,e.from_addr,e.to_addrs,e.cc_addrs,e.bcc_addrs,e.attachments,e.body_text"
    queries=[f"SELECT e.id,{fields} FROM emails e WHERE "]
    if field=="any":
        queries.append("SELECT e.id,p.text_content FROM mime_parts p JOIN emails e ON e.id=p.email_id WHERE p.text_content IS NOT NULL AND ")
    clause,params=scope
    for sql in queries:
        with conn.cursor(name=table+"_scan") as cur:
            cur.itersize=32
            cur.execute(sql+clause,params)
            ids=set()
            for row in cur:
                if any(v is not None and pattern.search(v) for key,v in row.items() if key!="id"):
                    ids.add(row["id"])
                if len(ids)>=1000:
                    conn.execute(f"INSERT INTO {table} SELECT unnest(%s::bigint[]) ON CONFLICT DO NOTHING",(list(ids),))
                    ids.clear()
            if ids:
                conn.execute(f"INSERT INTO {table} SELECT unnest(%s::bigint[]) ON CONFLICT DO NOTHING",(list(ids),))
    return f"e.id IN (SELECT id FROM {table})"
