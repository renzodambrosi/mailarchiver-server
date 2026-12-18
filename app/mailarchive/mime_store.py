"""Scomposizione byte-esatta di un messaggio RFC 5322 / MIME in un albero di nodi
e ricostruzione identica all'originale.

Ogni nodo conserva:
  header_raw  i byte esatti dell'intestazione (comprese le righe ripiegate)
  sep         la riga vuota che separa intestazione e corpo (b"\\r\\n", b"\\n" o b"")
  lead        i byte che precedono il nodo nel corpo del genitore (delimitatore MIME)
  preamble    (multipart) i byte prima del primo delimitatore
  tail        (multipart) delimitatore di chiusura + epilogo
  body        (foglia) il corpo grezzo, così come trasmesso

render(node) == raw originale, per costruzione. Le foglie possono essere salvate in
forma "compatta" (contenuto decodificato + parametri di codifica) solo se la
ri-codifica riproduce esattamente i byte originali.
"""
from __future__ import annotations

import base64
import binascii
import quopri
import re
from dataclasses import dataclass, field
from email import message_from_bytes
from email import policy as _policy
from email.header import decode_header, make_header
from email.message import Message
from email.utils import collapse_rfc2231_value

_HDR_END = re.compile(rb"\r?\n(\r?\n)")
IDENTITY_CTE = {"", "7bit", "8bit", "binary"}


def hdecode(value) -> str:
    """Decodifica un valore di intestazione (encoded-words, utf-8 grezzo)."""
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    try:
        value = value.encode("ascii", "surrogateescape").decode("utf-8")
    except UnicodeDecodeError:
        value = value.encode("ascii", "surrogateescape").decode("latin-1")
    except UnicodeEncodeError:
        pass
    try:
        return str(make_header(decode_header(value))).strip()
    except Exception:
        return value.strip()


def split_header_body(raw: bytes) -> tuple[bytes, bytes, bytes]:
    if raw.startswith(b"\r\n"):
        return b"", b"\r\n", raw[2:]
    if raw.startswith(b"\n"):
        return b"", b"\n", raw[1:]
    m = _HDR_END.search(raw)
    if not m:
        return raw, b"", b""
    return raw[: m.start(1)], m.group(1), raw[m.end(1):]


@dataclass
class Node:
    path: str
    header_raw: bytes
    sep: bytes
    lead: bytes = b""
    kind: str = "leaf"  # leaf | multipart | message
    preamble: bytes = b""
    tail: bytes = b""
    body: bytes = b""
    children: list["Node"] = field(default_factory=list)
    hdr: Message | None = None
    # attributi derivati
    content_type: str = "text/plain"
    charset: str | None = None
    filename: str | None = None
    disposition: str | None = None
    content_id: str | None = None
    cte: str = ""
    boundary: str | None = None

    # ------------------------------------------------------------------
    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()

    @property
    def maintype(self) -> str:
        return self.content_type.split("/", 1)[0]

    @property
    def is_attachment(self) -> bool:
        if self.kind != "leaf":
            return False
        return bool(self.filename) or self.disposition == "attachment"

    def render(self) -> bytes:
        return b"".join(self._render_iter())

    def _render_iter(self):
        yield self.header_raw
        yield self.sep
        if self.kind == "multipart":
            yield self.preamble
            for c in self.children:
                yield c.lead
                yield from c._render_iter()
            yield self.tail
        elif self.kind == "message":
            for c in self.children:
                yield c.lead
                yield from c._render_iter()
        else:
            yield self.body

    def decoded(self) -> bytes:
        return decode_body(self.body, self.cte)

    def size(self) -> int:
        return len(self.render())


def decode_body(body: bytes, cte: str) -> bytes:
    cte = (cte or "").lower()
    if cte == "base64":
        try:
            return base64.b64decode(body + b"===", validate=False)
        except (binascii.Error, ValueError):
            cleaned = re.sub(rb"[^A-Za-z0-9+/]", b"", body)
            cleaned = cleaned[: len(cleaned) - len(cleaned) % 4]
            return base64.b64decode(cleaned)
    if cte == "quoted-printable":
        return quopri.decodestring(body)
    if cte in ("x-uuencode", "uuencode", "x-uue"):
        try:
            out = []
            for line in body.splitlines():
                if line.startswith((b"begin ", b"end")) or not line.strip():
                    continue
                out.append(binascii.a2b_uu(line))
            return b"".join(out)
        except Exception:
            return body
    return body


def parse_headers(header_raw: bytes, sep: bytes = b"\n") -> Message:
    return message_from_bytes(header_raw + (sep or b"\n"), policy=_policy.compat32)


def _header_info(node: Node, default_ct: str = "text/plain") -> None:
    msg = parse_headers(node.header_raw, node.sep)
    node.hdr = msg
    ct = msg.get("Content-Type")
    if ct:
        node.content_type = (msg.get_content_type() or default_ct).lower()
    else:
        node.content_type = default_ct
    try:
        node.charset = msg.get_content_charset()
    except Exception:
        node.charset = None
    node.cte = str(msg.get("Content-Transfer-Encoding", "") or "").strip().lower()
    try:
        b = msg.get_param("boundary")
        node.boundary = collapse_rfc2231_value(b) if b else None
    except Exception:
        node.boundary = None
    fn = None
    try:
        fn = msg.get_filename()
    except Exception:
        pass
    if not fn:
        try:
            n = msg.get_param("name")
            fn = collapse_rfc2231_value(n) if n else None
        except Exception:
            fn = None
    node.filename = hdecode(fn) if fn else None
    try:
        node.disposition = msg.get_content_disposition()
    except Exception:
        node.disposition = None
    cid = msg.get("Content-ID")
    node.content_id = str(cid).strip().strip("<>") if cid else None


def _delimiters(body: bytes, boundary: str):
    b = re.escape(boundary.encode("latin-1", "replace"))
    pat = re.compile(rb"(?m)^--" + b + rb"(--)?[ \t]*(?:\r?\n|$)")
    for m in pat.finditer(body):
        start = m.start()
        if start >= 2 and body[start - 2:start] == b"\r\n":
            start -= 2
        elif start >= 1 and body[start - 1:start] == b"\n":
            start -= 1
        yield start, m.end(), bool(m.group(1))


def parse(raw: bytes, path: str = "", lead: bytes = b"", default_ct: str = "text/plain", depth: int = 0) -> Node:
    header_raw, sep, body = split_header_body(raw)
    node = Node(path=path, header_raw=header_raw, sep=sep, lead=lead)
    _header_info(node, default_ct)
    if depth > 40:
        node.body = body
        return node

    if node.maintype == "multipart" and node.boundary:
        delims = list(_delimiters(body, node.boundary))
        opens = []
        close = None
        for d in delims:
            if d[2]:
                close = d
                break
            opens.append(d)
        if opens:
            node.kind = "multipart"
            node.preamble = body[: opens[0][0]]
            child_ct = "message/rfc822" if node.content_type == "multipart/digest" else "text/plain"
            for i, (dstart, dend, _) in enumerate(opens):
                if i + 1 < len(opens):
                    cend = opens[i + 1][0]
                elif close:
                    cend = close[0]
                else:
                    cend = len(body)
                cpath = f"{path}.{i + 1}" if path else str(i + 1)
                node.children.append(
                    parse(body[dend:cend], cpath, body[dstart:dend], child_ct, depth + 1)
                )
            node.tail = body[close[0]:] if close else b""
            return node

    if node.content_type in ("message/rfc822", "message/global") and node.cte in IDENTITY_CTE and body:
        node.kind = "message"
        cpath = f"{path}.1" if path else "1"
        node.children.append(parse(body, cpath, b"", "text/plain", depth + 1))
        return node

    node.body = body
    return node


# ----------------------------------------------------------------------
# Rappresentazione compatta delle foglie

def _detect_eol(body: bytes) -> bytes:
    i = body.find(b"\n")
    if i > 0 and body[i - 1:i] == b"\r":
        return b"\r\n"
    return b"\n"


def compact_leaf(body: bytes, cte: str):
    """Ritorna (decoded, params) se è possibile ricostruire esattamente il corpo
    a partire dal contenuto decodificato, altrimenti None."""
    cte = (cte or "").lower()
    if cte in IDENTITY_CTE:
        return body, {"enc": "id"}
    if cte != "base64":
        return None
    try:
        decoded = base64.b64decode(body, validate=False)
    except (binascii.Error, ValueError):
        return None
    eol = _detect_eol(body)
    first = body.split(b"\n", 1)[0].rstrip(b"\r")
    ll = len(first)
    if ll == 0:
        return None
    enc = base64.b64encode(decoded)
    canon = eol.join(enc[i:i + ll] for i in range(0, len(enc), ll))
    if not body.startswith(canon):
        return None
    suffix = body[len(canon):]
    if suffix.strip(b"\r\n \t") != b"":
        return None
    params = {"enc": "b64", "ll": ll, "eol": eol.decode(), "suffix": suffix.decode("latin-1")}
    if expand_leaf(decoded, params) != body:
        return None
    return decoded, params


def expand_leaf(decoded: bytes, params: dict) -> bytes:
    if params.get("enc") == "id":
        return decoded
    if params.get("enc") == "b64":
        ll = int(params["ll"])
        eol = params["eol"].encode()
        enc = base64.b64encode(decoded)
        canon = eol.join(enc[i:i + ll] for i in range(0, len(enc), ll))
        return canon + params.get("suffix", "").encode("latin-1")
    raise ValueError(f"codifica sconosciuta {params!r}")


def text_of(node: Node, decoded: bytes | None = None) -> str:
    data = node.decoded() if decoded is None else decoded
    for cs in (node.charset, "utf-8", "cp1252", "latin-1"):
        if not cs:
            continue
        try:
            return data.decode(cs)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", "replace")
