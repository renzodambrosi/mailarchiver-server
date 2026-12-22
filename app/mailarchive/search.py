"""Costruzione delle query di ricerca (libera + avanzata con AND/OR per campo)."""
from __future__ import annotations

from . import db
from .expression import expression
from .config import settings

SORTS = {
    "date": "e.date", "from": "lower(e.from_addr)", "to": "lower(e.to_addrs)", "cc": "lower(e.cc_addrs)",
    "bcc": "lower(e.bcc_addrs)", "subject": "lower(e.subject)", "attachments": "lower(e.attachments)",
}
ADDR_COLS = {"from": "e.from_addr", "to": "e.to_addrs", "cc": "e.cc_addrs", "bcc": "e.bcc_addrs"}


class _Q:
    def __init__(self):
        self.args: dict = {}
        self.n = 0

    def p(self, value) -> str:
        self.n += 1
        k = f"p{self.n}"
        self.args[k] = value
        return f"%({k})s"


def _like(v: str) -> str:
    v = v.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{v}%"


def _free(q: _Q, text: str) -> str:
    ts = f"websearch_to_tsquery('archive', {q.p(text)})"
    ors = [f"e.tsv @@ {ts}", f"e.id IN (SELECT email_id FROM mime_parts WHERE tsv @@ {ts})"]
    t = text.strip().strip('"')
    if len(t) >= 3 and not any(c in t for c in ' "'):
        lk = q.p(_like(t))
        ors += [f"{c} ILIKE {lk}" for c in ADDR_COLS.values()]
        ors += [f"e.subject ILIKE {lk}", f"e.attachments ILIKE {lk}"]
    return "(" + " OR ".join(ors) + ")"


PART_FIELDS={"part_min","part_max","extension","mime","attachments"}


def matching_part(q,rules):
    """Fold a single attachment group at the position of its first condition."""
    expr=None
    for rule in rules:
        f=rule.get("field")
        value=(rule.get("value") or "").strip()
        if f not in PART_FIELDS or not value:
            continue
        if f=="attachments":
            sub=(f"coalesce(p.filename,'') ILIKE {q.p(_like(value))} OR "
                 f"coalesce(p.tsv @@ websearch_to_tsquery('archive',{q.p(value)}),false)")
        elif f=="mime":
            sub=f"lower(coalesce(p.content_type,''))={q.p(value.lower())}"
        elif f=="extension":
            suffix=q.p(value.lower() if value.startswith(".") else "."+value.lower())
            sub=f"right(lower(coalesce(p.filename,'')),length({suffix}::text))={suffix}"
        else:
            if not value.isascii() or not value.isdigit() or len(value)>18 or int(value)>9000000000000000:
                raise ValueError("Invalid size")
            op=">=" if f=="part_min" else "<="
            sub=f"p.size{op}{q.p(int(value)*1024)}"
        sub=("NOT " if rule.get("not") else "")+f"({sub})"
        op="OR" if str(rule.get("op","AND")).upper()=="OR" else "AND"
        expr=sub if expr is None else f"({expr} {op} {sub})"
    return f"e.id IN (SELECT p.email_id FROM mime_parts p WHERE p.is_attachment AND ({expr}))"


def _field(q: _Q, field: str, value: str) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    if field in ("message_min","message_max","part_min","part_max","thread"):
        if not value.isascii() or not value.isdigit() or len(value)>18:
            raise ValueError("Expected a positive integer")
        if field=="thread":
            return f"""e.id IN (WITH RECURSIVE links AS MATERIALIZED (
                SELECT id,msgid_norm AS token FROM emails WHERE purged_at IS NULL AND msgid_norm<>''
                UNION ALL SELECT id,lower(trim(m[1])) FROM emails
                CROSS JOIN LATERAL regexp_matches(concat_ws(' ',references_hdr,in_reply_to),'<([^<>]+)>','g') m
                WHERE purged_at IS NULL AND trim(m[1])<>''),
                chain(id) AS (SELECT {q.p(int(value))}::bigint UNION
                SELECT b.id FROM chain c JOIN links a ON a.id=c.id JOIN links b ON b.token=a.token)
                SELECT id FROM chain)"""
        if int(value)>9000000000000000:
            raise ValueError("Size too large")
        op=">=" if field.endswith("min") else "<="
        bound=q.p(int(value)*1024)
        if field.startswith("message"):
            return f"e.raw_size{op}{bound}"
        return f"e.id IN (SELECT email_id FROM mime_parts WHERE is_attachment AND size{op}{bound})"
    if field=="duplicate_of":
        if not value.isascii() or not value.isdigit() or len(value)>18:
            return "FALSE"
        return f"e.id IN (SELECT d.id FROM emails d JOIN emails a ON d.msgid_norm=a.msgid_norm AND coalesce(d.from_addr,'')=coalesce(a.from_addr,'') WHERE a.id={q.p(int(value))} AND a.msgid_norm<>'' AND d.purged_at IS NULL)"
    if field in ("extension","mime"):
        value=value.lower()
        if field=="extension" and not value.startswith("."):
            value="."+value
        arg=q.p(value)
        expr=f"right(lower(filename),length({arg}::text))" if field=="extension" else "lower(content_type)"
        return f"e.id IN (SELECT email_id FROM mime_parts WHERE is_attachment AND {expr}={arg})"
    role=field.removesuffix("_domain")
    if role in ("sender","recipient","all"):
        column="domain" if field.endswith("_domain") else "address"
        restrict=" AND role IN ('sender','recipient')" if role=="all" else f" AND role={q.p(role)}"
        return f"e.id IN (SELECT email_id FROM address_book WHERE {column}={q.p(value.lower())}{restrict})"
    if field in ADDR_COLS:
        return f"{ADDR_COLS[field]} ILIKE {q.p(_like(value))}"
    if field == "subject":
        return f"e.subject ILIKE {q.p(_like(value))}"
    if field == "text":
        return f"e.body_tsv @@ websearch_to_tsquery('archive', {q.p(value)})"
    if field == "attachments":
        ts = f"websearch_to_tsquery('archive', {q.p(value)})"
        return f"(e.id IN (SELECT email_id FROM mime_parts WHERE tsv @@ {ts}) OR e.attachments ILIKE {q.p(_like(value))})"
    if field == "folder":
        return f"e.id IN (SELECT email_id FROM email_locations WHERE NOT hidden AND vfolder ILIKE {q.p(_like(value))})"
    if field == "any":
        return _free(q, value)
    return None


def predicate(q, field, value, regex=False):
    if regex and value:
        from .re2_search import match_ids
        return match_ids(q.conn,field,value,q.scope)
    if field in ("any","text") and not q.legacy:
        return expression(value,lambda term:_field(q,field,term))
    result=_field(q,field,value)
    if value and not result:
        raise ValueError("Criterio non supportato: "+field)
    return result


def build_where(params: dict, conn, intake=None) -> tuple[str, dict]:
    q = _Q()
    q.conn=conn
    q.legacy=bool(params.get("legacy_search"))
    q.scope=("e.purged_at IS NOT NULL" if params.get("trash") else "e.purged_at IS NULL",{})
    if intake is not None:
        q.scope=(q.scope[0]+" AND e.intake=%(batch)s",{"batch":intake})
    conds = []
    if params.get("q_regex") or any(a.get("regex") for a in params.get("adv") or []):
        common=dict(params,q=None,q_regex=False,adv=[])
        where,args=build_where(common,conn)
        q.scope=(q.scope[0]+" AND "+where,dict(q.scope[1],**args))
    if (params.get("q") or "").strip():
        conds.append(predicate(q, "any", params["q"].strip(),params.get("q_regex")))
    expr = None
    grouped=False
    for c in params.get("adv") or []:
        if params.get("same_attachment") and c.get("field") in PART_FIELDS:
            if grouped or not (c.get("value") or "").strip():
                continue
            grouped=True
            sub=matching_part(q,params["adv"])
        else:
            sub=predicate(q,c.get("field",""),c.get("value",""),c.get("regex"))
            if not sub:
                continue
            if c.get("not"):
                sub=f"NOT {sub}"
        op = "OR" if str(c.get("op", "AND")).upper() == "OR" else "AND"
        expr = sub if expr is None else f"({expr} {op} {sub})"
    if expr:
        conds.append(expr)
    if params.get("date_from"):
        conds.append(f"e.date >= ({q.p(params['date_from'])}::date)::timestamp AT TIME ZONE {q.p(settings.tz)}")
    if params.get("date_to"):
        conds.append(f"e.date < ({q.p(params['date_to'])}::date + 1)::timestamp AT TIME ZONE {q.p(settings.tz)}")
    if params.get("has_attachments"):
        conds.append("e.attachment_count > 0")
    if params.get("vfolder"):
        # la cartella include le sottocartelle
        vf = params["vfolder"]
        conds.append(f"e.id IN (SELECT email_id FROM email_locations WHERE NOT hidden AND (vfolder = {q.p(vf)} "
                     f"OR vfolder LIKE {q.p(_like(vf)[1:-1] + '/%')}))")
    conds.append("e.purged_at IS NOT NULL" if params.get("trash") else "e.purged_at IS NULL")
    return " AND ".join(conds), q.args


def count(params: dict) -> int:
    with db.conn() as c:
        where,args=build_where(params,c)
        return c.execute(f"SELECT count(*) AS n FROM emails e WHERE {where}", args).fetchone()["n"]


def conversations(rows,offset,size):
    import re,sqlite3
    from contextlib import closing
    # The temporary file is private to this search and removed on close.
    with closing(sqlite3.connect("")) as cache:
        cache.executescript("""
            PRAGMA temp_store=FILE;
            PRAGMA cache_size=-4096;
            PRAGMA journal_mode=OFF;
            CREATE TABLE links(token TEXT PRIMARY KEY,g INTEGER) WITHOUT ROWID;
            CREATE INDEX lg ON links(g);
            CREATE TABLE msgs(id INTEGER,g INTEGER);
            CREATE INDEX mg ON msgs(g);
            BEGIN;
        """)
        for group,row in enumerate(rows,1):
            refs=(row["references_hdr"] or "")+" "+(row["in_reply_to"] or "")
            for key in [row["msgid_norm"],*re.findall(r"<([^<>]+)>",refs)]:
                if not key:
                    continue
                token=key.strip().lower()
                other=cache.execute("SELECT g FROM links WHERE token=?",(token,)).fetchone()
                if not other:
                    cache.execute("INSERT INTO links VALUES(?,?)",(token,group))
                elif other[0]!=group:
                    group,last=sorted((group,other[0]))
                    cache.execute("UPDATE links SET g=? WHERE g=?",(group,last))
                    cache.execute("UPDATE msgs SET g=? WHERE g=?",(group,last))
            cache.execute("INSERT INTO msgs VALUES(?,?)",(row["id"],group))
        total=cache.execute("SELECT count(DISTINCT g) FROM msgs").fetchone()[0]
        heads=cache.execute("SELECT g,id FROM msgs WHERE rowid=g ORDER BY rowid LIMIT ? OFFSET ?",(size,offset))
        return total,{mid:[r[0] for r in cache.execute("SELECT id FROM msgs WHERE g=? ORDER BY rowid",(g,))]
                      for g,mid in heads}


def search(params: dict, with_count: bool = True) -> dict:
    sort = SORTS.get(params.get("sort") or "date", "e.date")
    direction = "ASC" if str(params.get("dir", "desc")).lower() == "asc" else "DESC"
    size = max(1, min(int(params.get("size") or 50), 500))
    page = max(1, int(params.get("page") or 1))
    with db.conn() as c:
        where,args=build_where(params,c)
        args.update(tz=settings.tz, lim=size, off=(page - 1) * size)
        total = c.execute(f"SELECT count(*) AS n FROM emails e WHERE {where}", args).fetchone()["n"] \
            if with_count else None
        members={}
        if params.get("group_threads"):
            with c.cursor(name="conversation_ids") as cursor:
                cursor.execute(f"""SELECT e.id,e.msgid_norm,e.references_hdr,e.in_reply_to FROM emails e
                  WHERE {where} ORDER BY {sort} {direction} NULLS LAST,e.id {direction}""",args)
                cursor.itersize=256
                total,members=conversations(cursor,args["off"],size)
            args.update(heads=list(members),off=0)
            where="e.id=ANY(%(heads)s)"
        elif isinstance(params.get("subset"),list):
            args["subset"]=[int(x) for x in params["subset"]]
            where=f"({where}) AND e.id=ANY(%(subset)s)"
        rows = c.execute(
            f"""SELECT e.id, to_char(e.date AT TIME ZONE %(tz)s, 'YYYY-MM-DD HH24:MI') AS date,
                       e.from_addr, e.to_addrs, e.cc_addrs, e.bcc_addrs, e.subject, e.attachments,
                       e.raw_size,e.attachment_count, e.seen, e.flagged, e.purged_at IS NOT NULL AS purged
                FROM emails e WHERE {where}
                ORDER BY {sort} {direction} NULLS LAST, e.id {direction}
                LIMIT %(lim)s OFFSET %(off)s""",
            args,
        ).fetchall()
        if params.get("attachment_preview"):
            index={row["id"]:row for row in rows}
            for row in rows:
                row["parts"]=[]
            for part in c.execute("""SELECT p.email_id,p.path,p.filename,p.size,e.raw_sha256 FROM mime_parts p
                    JOIN emails e ON e.id=p.email_id WHERE e.id=ANY(%s) AND p.is_attachment AND p.path<>''
                    AND p.kind='leaf' AND e.raw_fallback IS NULL""",(list(index),)):
                index[part["email_id"]]["parts"].append(part)
    if members:
        for row in rows:
            row["members"]=members[row["id"]]
    return {"total": total, "page": page, "size": size, "items": rows}


def resolve_ids(params: dict) -> list[int]:
    with db.conn() as c:
        where,args=build_where(params,c)
        with c.cursor(name="target_ids") as cur:
            cur.execute(f"SELECT e.id FROM emails e WHERE {where}",args)
            return [r["id"] for r in cur]
