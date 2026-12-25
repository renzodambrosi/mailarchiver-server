"""Archiviazione di un messaggio nel database e ricostruzione dell'EML originale."""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from email.utils import getaddresses, parsedate_to_datetime

from psycopg.types.json import Jsonb

from . import mime_store as ms
from .config import settings
from .langdetect import detect_lang

log = logging.getLogger(__name__)

INLINE_MAX = 2048  # foglie più piccole restano inline (body_raw)
TSV_MAX = 500_000
LARGE_LEAF = 16 * 1024**2
CHUNK = 4 * 1024**2


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def normalize_msgid(v: str | None) -> str | None:
    if not v:
        return None
    v = ms.hdecode(v).strip()
    m = re.search(r"<([^<>]+)>", v)
    v = (m.group(1) if m else v).strip().lower()
    return v or None


def fmt_addrs(values) -> str:
    vals = [ms.hdecode(v) for v in values if v]
    if not vals:
        return ""
    out = []
    for name, addr in getaddresses(vals):
        name, addr = name.strip(), addr.strip()
        if name and addr and name.lower() != addr.lower():
            out.append(f"{name} <{addr}>")
        elif addr or name:
            out.append(addr or name)
    return ", ".join(out)


def parse_date(hdr, internal_date=None):
    for v in [hdr.get("Date")] if hdr is not None else []:
        if not v:
            continue
        try:
            d = parsedate_to_datetime(ms.hdecode(v))
            if d is not None:
                if d.tzinfo is None:
                    d = d.replace(tzinfo=timezone.utc)
                if 1970 <= d.year <= 2100:
                    return d
        except Exception:  # noqa: BLE001
            pass
    if internal_date:
        return internal_date
    if hdr is not None:
        for rec in hdr.get_all("Received") or []:
            part = str(rec).rsplit(";", 1)
            if len(part) == 2:
                try:
                    d = parsedate_to_datetime(part[1].strip())
                    if d.tzinfo is None:
                        d = d.replace(tzinfo=timezone.utc)
                    return d
                except Exception:  # noqa: BLE001
                    continue
    return None


def html_to_text(html: str) -> str:
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "lxml")
        for t in soup(["script", "style", "head"]):
            t.decompose()
        text = soup.get_text("\n")
    except Exception:  # noqa: BLE001
        text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def body_nodes(root: ms.Node):
    """Trova le parti testuali che costituiscono il corpo (escluse le email allegate)."""
    plain = html = None

    def visit(n: ms.Node):
        nonlocal plain, html
        if n.kind == "message" and n is not root:
            return  # email inoltrata come allegato: indicizzata come parte
        if n.kind == "leaf":
            if n.disposition == "attachment" or n.filename:
                return
            if n.content_type == "text/plain" and plain is None:
                plain = n
            elif n.content_type == "text/html" and html is None:
                html = n
            return
        for c in n.children:
            visit(c)

    visit(root)
    return plain, html


def needs_extraction(n: ms.Node) -> bool:
    ct = n.content_type
    if ct.startswith("multipart/"):
        return False
    if ct in ("application/pgp-signature", "application/pkcs7-signature", "application/x-pkcs7-signature"):
        return False
    return True


def moved_folder(cur, vfolder: str) -> str:
    """Applica gli spostamenti di cartella (folder_moves) a un percorso."""
    seen = {vfolder}
    for _ in range(20):  # spostamenti in sequenza (cartella spostata, poi una sua sottocartella, ...)
        row = cur.execute(
            """SELECT src, dst FROM folder_moves WHERE src = %s OR left(%s, length(src) + 1) = src || '/'
               ORDER BY length(src) DESC LIMIT 1""", (vfolder, vfolder)).fetchone()
        if not row:
            break
        vfolder = row["dst"] + vfolder[len(row["src"]):]
        if vfolder in seen:  # ciclo: ci si ferma
            break
        seen.add(vfolder)
    return vfolder


def add_locations(cur, email_id: int, locations: list[dict]):
    for loc in locations or []:
        if loc.get("vfolder"):
            loc = {**loc, "vfolder": moved_folder(cur, loc["vfolder"])}
        cur.execute(
            """INSERT INTO email_locations
               (email_id, vfolder, source_type, source_path, account_id, folder, uidvalidity, uid, internal_date,
                hidden)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (
                email_id, loc.get("vfolder") or "Archivio", loc.get("source_type", "file"),
                loc.get("source_path"), loc.get("account_id"), loc.get("folder"),
                loc.get("uidvalidity"), loc.get("uid"), loc.get("internal_date"), bool(loc.get("hidden")),
            ),
        )


def _put_blob(cur, data: bytes) -> str:
    h = sha256(data)
    cur.execute(
        "INSERT INTO blobs(sha256, size, data) VALUES (%s,%s,%s) ON CONFLICT (sha256) DO NOTHING",
        (h, len(data), data),
    )
    return h


def store_message(cur, raw: bytes, locations: list[dict] | None = None, internal_date=None,
                  extracted: dict | None = None, flags: dict | None = None, by_hash=False, check=lambda:None) -> tuple[int, bool]:
    """Archivia un messaggio. Ritorna (email_id, nuovo?)."""
    h = sha256(raw)
    cur.execute("SELECT id FROM emails WHERE raw_sha256=%s UNION ALL SELECT email_id FROM stripped_messages WHERE original_sha=%s", (h,h))
    row = cur.fetchone()
    if row:
        add_locations(cur, row["id"], locations)
        return row["id"], False

    root = ms.parse(raw)
    large={}
    if isinstance(raw,memoryview):
        exact=hashlib.sha256()
        for block in root._render_iter():
            exact.update(block)
        if exact.hexdigest()!=h:
            raise ValueError("MIME reconstruction failed")
        for node in root.walk():
            if node.kind=="leaf":
                if len(node.body)>LARGE_LEAF:
                    large[node.path]=node.body
                    # A bounded excerpt is sufficient for the body viewer.
                    node.body=bytes(node.body[:TSV_MAX]) if node.maintype=="text" and not node.is_attachment else b""
                else:
                    node.body=bytes(node.body)
    hdr = root.hdr
    message_id = hdr.get("Message-ID") or hdr.get("Message-Id")
    msgid_norm = normalize_msgid(message_id)
    from_addr = fmt_addrs(hdr.get_all("From") or [])

    if not by_hash and settings.dedup_mode == "message-id" and msgid_norm:
        cur.execute("SELECT id FROM emails WHERE msgid_norm=%s AND from_addr=%s AND NOT EXISTS (SELECT 1 FROM email_locations l WHERE l.email_id=emails.id AND l.source_path='Exchange' AND l.vfolder='Exchange/IMAP4') LIMIT 1", (msgid_norm, from_addr))
        row = cur.fetchone()
        if row:
            add_locations(cur, row["id"], locations)
            return row["id"], False

    subject = ms.hdecode(hdr.get("Subject"))
    to_addrs = fmt_addrs(hdr.get_all("To") or [])
    cc_addrs = fmt_addrs(hdr.get_all("Cc") or [])
    bcc_addrs = fmt_addrs(hdr.get_all("Bcc") or [])
    reply_to = fmt_addrs(hdr.get_all("Reply-To") or [])
    date = parse_date(hdr, internal_date)

    plain, html = body_nodes(root)
    body_text = ""
    if plain is not None:
        body_text = ms.text_of(plain)
    if html is not None and (not body_text.strip()):
        body_text = html_to_text(ms.text_of(html))
    body_text = body_text.replace("\x00", "")
    lang = detect_lang(body_text[:4000]) if body_text.strip() else None

    atts = [n for n in root.walk() if n.is_attachment]
    att_names = ", ".join(n.filename or f"senza-nome.{n.content_type.split('/')[-1]}" for n in atts)

    fallback = None
    if not isinstance(raw,memoryview) and root.render() != raw:  # non dovrebbe mai accadere: rete di sicurezza
        log.warning("Inexact reconstruction, retaining the entire original")
        fallback = _put_blob(cur, raw)

    cur.execute(
        """INSERT INTO emails (raw_sha256, raw_size, raw_fallback, message_id, msgid_norm, date, date_header,
             subject, from_addr, to_addrs, cc_addrs, bcc_addrs, reply_to, in_reply_to, references_hdr,
             attachments, attachment_count, body_text, lang, seen, flagged, tsv, body_tsv)
           VALUES (%(h)s,%(size)s,%(fb)s,%(mid)s,%(midn)s,%(date)s,%(dh)s,%(subj)s,%(fr)s,%(to)s,%(cc)s,%(bcc)s,
             %(rt)s,%(irt)s,%(refs)s,%(att)s,%(attc)s,%(body)s,%(lang)s,%(seen)s,%(flagged)s,
             setweight(safe_tsv(%(subj)s),'A') || setweight(safe_tsv(%(addrs)s),'B')
               || setweight(safe_tsv(%(att)s),'B') || setweight(safe_tsv(left(%(body)s, %(tmax)s)),'C'),
             safe_tsv(left(%(body)s, %(tmax)s)))
           RETURNING id""",
        {
            "h": h, "size": len(raw), "fb": fallback, "mid": ms.hdecode(message_id) if message_id else None,
            "midn": msgid_norm, "date": date, "dh": ms.hdecode(hdr.get("Date")) or None, "subj": subject,
            "fr": from_addr, "to": to_addrs, "cc": cc_addrs, "bcc": bcc_addrs, "rt": reply_to,
            "irt": ms.hdecode(hdr.get("In-Reply-To")) or None, "refs": ms.hdecode(hdr.get("References")) or None,
            "att": att_names, "attc": len(atts), "body": body_text, "lang": lang,
            "seen": bool((flags or {}).get("seen")), "flagged": bool((flags or {}).get("flagged")),
            "addrs": " ".join([from_addr, to_addrs, cc_addrs, bcc_addrs, reply_to]), "tmax": TSV_MAX,
        },
    )
    email_id = cur.fetchone()["id"]

    body_ids = {id(plain), id(html)} - {id(None)}
    for n in root.walk():
        parent_path = n.path.rsplit(".", 1)[0] if "." in n.path else ("" if n.path else None)
        blob_sha = enc = body_raw = None
        size = None
        status, text, tlang, method, ocr = "none", None, None, None, False
        if n.kind == "leaf":
            decoded = n.decoded()
            size = len(decoded)
            comp = ms.compact_leaf(n.body, n.cte) if len(n.body) >= INLINE_MAX else None
            if n.path in large:
                wire=large[n.path]
                size=len(wire)
                if n.cte=="base64":
                    # Count alphabet bytes without decoding the entire attachment.
                    chars=sum(len(bytes(wire[i:i+CHUNK]).translate(None,b" \t\n\r="))
                              for i in range(0,len(wire),CHUNK))
                    size=chars*3//4
                enc=Jsonb({"chunks":(len(wire)+CHUNK-1)//CHUNK})
                body_raw=n.body
            elif comp:
                blob_sha = _put_blob(cur, comp[0])
                enc = Jsonb(comp[1])
            else:
                body_raw = n.body
            if id(n) in body_ids:
                status, method = "done", "body"
                text = ms.text_of(n, decoded)
                if n.content_type == "text/html":
                    text = html_to_text(text)
                text = text.replace("\x00", "")
                tlang = lang
            elif needs_extraction(n):
                status = "pending"
            else:
                status = "skipped"
            ex = (extracted or {}).get(n.path)
            if ex and id(n) not in body_ids:
                status = ex.get("status") or "done"
                text, tlang, method, ocr = ex.get("text"), ex.get("lang"), ex.get("method"), bool(ex.get("ocr"))
        if n.path in large and size>settings.max_extract_bytes and status=="pending":
            status="skipped"
        is_body = id(n) in body_ids
        cur.execute(
            """INSERT INTO mime_parts (email_id, path, parent_path, kind, header_raw, sep, lead, preamble, tail,
                 body_raw, blob_sha256, enc_params, content_type, charset, filename, disposition, content_id, cte,
                 size, is_attachment, extract_status, extract_method, text_content, text_lang, ocr, tsv)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                 CASE WHEN %s THEN NULL ELSE safe_tsv(left(%s, %s)) END)""",
            (
                email_id, n.path, parent_path, n.kind, n.header_raw, n.sep, n.lead,
                n.preamble if n.kind == "multipart" else None, n.tail if n.kind == "multipart" else None,
                body_raw, blob_sha, enc, n.content_type, n.charset, n.filename, n.disposition, n.content_id,
                n.cte, size, n.is_attachment, status, method, text, tlang, ocr,
                is_body or text is None, text, TSV_MAX,
            ),
        )
        if n.path in large:
            for seq,i in enumerate(range(0,len(wire),CHUNK)):
                check()
                cur.execute("INSERT INTO mime_body_chunks(email_id,path,seq,data) VALUES (%s,%s,%s,%s)",
                            (email_id,n.path,seq,wire[i:i+CHUNK]))
    add_locations(cur, email_id, locations)
    return email_id, True


# ----------------------------------------------------------------------
# Ricostruzione

def _fetch_blobs(cur, shas) -> dict[str, bytes]:
    shas = [s for s in set(shas) if s]
    if not shas:
        return {}
    cur.execute("SELECT sha256, data FROM blobs WHERE sha256 = ANY(%s)", (shas,))
    return {r["sha256"]: bytes(r["data"]) for r in cur.fetchall()}


def leaf_body(row: dict, blobs: dict) -> bytes:
    if row["body_raw"] is not None:
        return bytes(row["body_raw"])
    if row["blob_sha256"]:
        return ms.expand_leaf(blobs[row["blob_sha256"]], row["enc_params"])
    return b""


def body_chunks(cur,eid,path,count):
    for seq in range(count):
        cur.execute("SELECT data FROM mime_body_chunks WHERE email_id=%s AND path=%s AND seq=%s",(eid,path,seq))
        row=cur.fetchone()
        if not row:
            raise ValueError("Missing MIME chunk")
        yield bytes(row["data"])


def attachment_blocks(cur,eid,path,chunks,cte):
    """Stream identity and base64 bodies without splitting a base64 quartet."""
    import base64
    pending=b""
    for block in body_chunks(cur,eid,path,chunks):
        if cte in ("quoted-printable","x-uuencode","uuencode","x-uue"):
            data=pending+block
            if cte=="quoted-printable":
                stop=len(data)-(1 if data.endswith(b"=") else 2 if data[-2:-1]==b"=" else 0)
            else:
                stop=data.rfind(b"\n")+1
                if len(data)-stop>65536:
                    raise ValueError("Invalid uuencode line")
            pending=data[stop:]
            if stop:
                yield ms.decode_body(data[:stop],cte)
            continue
        if cte!="base64":
            yield block
            continue
        data=pending+block.translate(None,b" \t\n\r")
        stop=len(data)//4*4
        if stop:
            yield base64.b64decode(data[:stop])
        pending=data[stop:]
    if pending:
        yield ms.decode_body(pending,cte)


def blob_stream(cur,sha,params):
    """Rebuild base64 across chunk boundaries, even with non-standard wrapping."""
    import base64
    step=3*256*1024
    encoded=params.get("enc")=="b64"
    width=int(params["ll"]) if encoded else 0
    eol=params["eol"].encode() if encoded else b""
    column=0
    offset=1
    while True:
        row=cur.execute("SELECT substring(data FROM %s FOR %s) AS block FROM blobs WHERE sha256=%s",
                        (offset,step,sha)).fetchone()
        if not row:
            raise ValueError("Missing blob")
        block=bytes(row["block"])
        if not block:
            break
        offset+=len(block)
        if not encoded:
            yield block
        else:
            data=base64.b64encode(block)
            if width<=0:
                raise ValueError("Invalid base64 width")
            first=min(width-column,len(data))
            out=bytearray(data[:first])
            for start in range(first,len(data),width):
                out.extend(eol)
                out.extend(data[start:start+width])
            column=(column+len(data)-1)%width+1
            yield bytes(out)
        if len(block)<step:
            break
    if encoded:
        yield params.get("suffix","").encode("latin-1")


def inline_blocks(cur,part_id,length):
    step=1024**2
    for start in range(0,length,step):
        yield bytes(cur.execute("SELECT substring(body_raw FROM %s FOR %s) AS block FROM mime_parts WHERE id=%s",
                                (start+1,step,part_id)).fetchone()["block"])


def load_tree(cur, email_id: int, mode="full") -> ms.Node | None:
    cur.execute(
        """SELECT id,path, parent_path, kind, header_raw, sep, lead, preamble, tail,
                  CASE WHEN %s AND octet_length(body_raw)>1048576 THEN NULL ELSE body_raw END AS body_raw,
                  octet_length(body_raw) AS body_size,blob_sha256, enc_params,
                  content_type, charset, filename, disposition, content_id, cte
           FROM mime_parts WHERE email_id=%s ORDER BY id""",
        (mode=="bounded",email_id),
    )
    rows = cur.fetchall()
    if not rows:
        return None
    blobs = {} if mode=="bounded" else _fetch_blobs(cur, [r["blob_sha256"] for r in rows])
    nodes: dict[str, ms.Node] = {}
    root = None
    for r in rows:
        n = ms.Node(
            path=r["path"], header_raw=bytes(r["header_raw"]), sep=bytes(r["sep"]), lead=bytes(r["lead"]),
            kind=r["kind"], preamble=bytes(r["preamble"] or b""), tail=bytes(r["tail"] or b""),
            content_type=r["content_type"] or "text/plain", charset=r["charset"], filename=r["filename"],
            disposition=r["disposition"], content_id=r["content_id"], cte=r["cte"] or "",
        )
        n.hdr = ms.parse_headers(n.header_raw, n.sep)
        if n.kind == "leaf":
            chunks=(r["enc_params"] or {}).get("chunks")
            if chunks and mode!="view":
                blocks=body_chunks(cur,email_id,r["path"],chunks)
                n.body=blocks if mode in ("stream","bounded") else b"".join(blocks)
            elif mode=="bounded" and r["blob_sha256"]:
                n.body=blob_stream(cur,r["blob_sha256"],r["enc_params"])
            elif mode=="bounded" and r["body_size"] and r["body_raw"] is None:
                n.body=inline_blocks(cur,r["id"],r["body_size"])
            else:
                n.body = leaf_body(r, blobs)
        nodes[n.path] = n
        if r["parent_path"] is None:
            root = n
        else:
            nodes[r["parent_path"]].children.append(n)
    return root


class PurgedError(Exception):
    """Email nel cestino locale: contenuto eliminato, restano solo i dati identificativi."""


def load_raw(cur, email_id: int) -> bytes:
    return b"".join(iter_raw(cur,email_id))


def iter_raw(cur,email_id,bounded=False):
    cur.execute("SELECT raw_fallback, purged_at FROM emails WHERE id=%s", (email_id,))
    row = cur.fetchone()
    if row is None:
        raise KeyError(email_id)
    if row["purged_at"]:
        raise PurgedError(f"email {email_id}: contenuto eliminato (cestino locale)")
    if row["raw_fallback"]:
        if bounded:
            yield from blob_stream(cur,row["raw_fallback"],{"enc":"id"})
        else:
            yield _fetch_blobs(cur, [row["raw_fallback"]])[row["raw_fallback"]]
        return
    root=load_tree(cur,email_id,"bounded" if bounded else "stream")
    if root:
        for part in root._render_iter():
            if isinstance(part,bytes):
                yield part
            else:
                yield from part


def part_content(cur, email_id: int, path: str) -> tuple[dict, bytes]:
    cur.execute(
        """SELECT path, kind, body_raw, blob_sha256, enc_params, cte, content_type, filename, charset
           FROM mime_parts WHERE email_id=%s AND path=%s""",
        (email_id, path),
    )
    r = cur.fetchone()
    if r is None:
        raise KeyError(path)
    if r["kind"] != "leaf":
        root = load_tree(cur, email_id)
        node = next(n for n in root.walk() if n.path == path)
        data = b"".join(c.lead + c.render() for c in node.children) if node.kind == "message" else node.render()
        return r, data
    chunks=(r["enc_params"] or {}).get("chunks")
    if chunks:
        wire=b"".join(body_chunks(cur,email_id,path,chunks))
        return r,ms.decode_body(wire,r["cte"] or "")
    if r["blob_sha256"] and r["enc_params"]:
        data = _fetch_blobs(cur, [r["blob_sha256"]])[r["blob_sha256"]]
        return r, data
    return r, ms.decode_body(bytes(r["body_raw"] or b""), r["cte"] or "")


def verify_email(cur, email_id: int) -> bool:
    row = cur.execute("SELECT raw_sha256 FROM emails WHERE id=%s", (email_id,)).fetchone()
    if row is None:
        return False
    try:
        digest=hashlib.sha256()
        for block in iter_raw(cur,email_id):
            digest.update(block)
        return digest.hexdigest()==row["raw_sha256"]
    except Exception:  # noqa: BLE001
        log.exception("Verifying message %s", email_id)
        return False


def takeout_canonical(raw: bytes) -> bytes:
    """Message without what Google Takeout alters: line endings, its two headers and mbox quoting."""
    head,sep,body=raw.replace(b"\r\n",b"\n").partition(b"\n\n")
    keep=[]
    skip=False
    for line in head.split(b"\n"):
        if not line.startswith((b" ",b"\t")):
            skip=line.partition(b":")[0].strip().lower() in (b"x-gm-thrid",b"x-gmail-labels")
        if not skip:
            keep.append(line)
    return b"\n".join(keep)+sep+re.sub(rb"(?m)^>+(?=From )",b"",body).rstrip(b"\n")


def takeout_lossy(raw: bytes) -> bytes:
    """What Takeout exports for bytes that are not valid UTF-8: U+FFFD, however many per sequence."""
    return re.sub("\ufffd+","\ufffd",raw.decode("utf-8","replace")).encode()


def refresh_text(cur, email_id: int, root: ms.Node):
    """Recompute headers, body and search text after recovering characters Takeout had destroyed."""
    hdr=root.hdr
    plain,html=body_nodes(root)
    text=ms.text_of(plain) if plain is not None else ""
    if html is not None and not text.strip():
        text=html_to_text(ms.text_of(html))
    text=text.replace("\x00","")
    nodes=list(root.walk())
    names=", ".join(n.filename or f"senza-nome.{n.content_type.split('/')[-1]}" for n in nodes if n.is_attachment)
    subject=ms.hdecode(hdr.get("Subject"))
    people=[fmt_addrs(hdr.get_all(k) or []) for k in ("From","To","Cc","Bcc","Reply-To")]
    cur.execute("""UPDATE emails SET subject=%s,from_addr=%s,to_addrs=%s,cc_addrs=%s,bcc_addrs=%s,reply_to=%s,
        attachments=%s,body_text=%s,tsv=setweight(safe_tsv(%s),'A') || setweight(safe_tsv(%s),'B')
        || setweight(safe_tsv(%s),'B') || setweight(safe_tsv(left(%s,%s)),'C'),body_tsv=safe_tsv(left(%s,%s)) WHERE id=%s""",
        (subject,*people,names,text,subject," ".join(people),names,text,TSV_MAX,text,TSV_MAX,email_id))
    for n in nodes:
        cur.execute("UPDATE mime_parts SET filename=%s WHERE email_id=%s AND path=%s",(n.filename,email_id,n.path))
        if n.kind!="leaf":
            continue
        if n is plain or n is html:
            part=ms.text_of(n)
            if n.content_type=="text/html":
                part=html_to_text(part)
            cur.execute("UPDATE mime_parts SET text_content=%s WHERE email_id=%s AND path=%s",
                        (part.replace("\x00",""),email_id,n.path))
        elif takeout_lossy(n.body)!=n.body:
            cur.execute("UPDATE mime_parts SET extract_status='pending' WHERE email_id=%s AND path=%s AND extract_status='done'",
                        (email_id,n.path))


def adopt_original(cur, email_id: int, raw: bytes) -> bool:
    """Replace a Takeout copy with the server's exact bytes, only if nothing else differs.

    Takeout also turns bytes that are not UTF-8 into U+FFFD: the original gets those characters back.

    Runs in the caller's transaction, which must be rolled back when it returns False.
    MIME rows are updated in place, so extracted text, OCR and folders are kept."""
    digest=sha256(raw)
    row=cur.execute("SELECT raw_sha256 FROM emails WHERE id=%s AND purged_at IS NULL FOR UPDATE",(email_id,)).fetchone()
    if not row or cur.execute("SELECT 1 FROM emails WHERE raw_sha256=%s",(digest,)).fetchone():
        return False
    old=load_raw(cur,email_id)
    if sha256(old)!=row["raw_sha256"]:
        return False
    ours,theirs=takeout_canonical(old),takeout_canonical(raw)
    lossy=ours!=theirs
    if lossy and (takeout_lossy(theirs)==theirs or takeout_lossy(ours)!=takeout_lossy(theirs)):
        return False
    root=ms.parse(raw)
    nodes={n.path:n for n in root.walk()}
    parts=cur.execute("SELECT id,path,kind,blob_sha256 FROM mime_parts WHERE email_id=%s",(email_id,)).fetchall()
    if root.render()!=raw or {(p["path"],p["kind"]) for p in parts}!={(n.path,n.kind) for n in nodes.values()}:
        return False
    fallback=cur.execute("SELECT raw_fallback FROM emails WHERE id=%s",(email_id,)).fetchone()["raw_fallback"]
    cur.execute("DELETE FROM mime_body_chunks WHERE email_id=%s",(email_id,))
    for p in parts:
        n=nodes[p["path"]]
        blob=enc=body=size=None
        if n.kind=="leaf":
            size=len(n.decoded())
            comp=ms.compact_leaf(n.body,n.cte) if len(n.body)>=INLINE_MAX else None
            if comp:
                blob,enc=_put_blob(cur,comp[0]),Jsonb(comp[1])
            else:
                body=n.body
        cur.execute("""UPDATE mime_parts SET header_raw=%s,sep=%s,lead=%s,preamble=%s,tail=%s,body_raw=%s,
            blob_sha256=%s,enc_params=%s,size=%s WHERE id=%s""",
            (n.header_raw,n.sep,n.lead,n.preamble if n.kind=="multipart" else None,
             n.tail if n.kind=="multipart" else None,body,blob,enc,size,p["id"]))
    cur.execute("UPDATE emails SET raw_sha256=%s,raw_size=%s,raw_fallback=NULL WHERE id=%s",(digest,len(raw),email_id))
    if lossy:
        refresh_text(cur,email_id,root)
    from .archive import gc_blobs
    gc_blobs(cur,[p["blob_sha256"] for p in parts]+[fallback])
    return verify_email(cur,email_id)


def now_utc():
    return datetime.now(timezone.utc)


def restore_originals(cur,mid,hashes):
    """Preserve prior wire hashes only for the corresponding archived message."""
    for digest in hashes:
        if not isinstance(digest,str) or len(digest)!=64 or set(digest)-set("0123456789abcdef"):
            raise ValueError("Invalid original SHA-256")
        cur.execute("""INSERT INTO stripped_messages(email_id,original_sha)
            VALUES(%s,%s) ON CONFLICT(original_sha) DO NOTHING""",(mid,digest))
