"""Server IMAP "di deposito".

Si aggiunge al client di posta come un normale account: mostra INBOX e le cartelle create
dal client, sempre vuote (così il client non deve sincronizzare milioni di messaggi).
Copiando o spostando email su queste cartelle, il client esegue APPEND: il messaggio viene
archiviato byte per byte e il server risponde OK solo dopo il commit sul database, quindi uno
"sposta" non può perdere messaggi. La cartella IMAP diventa la cartella virtuale "IMAP/<nome>".
"""
from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import secrets
import ssl
from datetime import datetime, timedelta, timezone

import httpx
from .util import imap_quote, imap_utf7_decode

log = logging.getLogger("imap")
MAX_APPEND = int(os.environ.get("IMAP_MAX_APPEND_MB", "500")) * 1024 * 1024
MAX_LINE = 65536
UIDVALIDITY = 1


class ProtocolError(Exception):
    pass


class Literal(bytes):
    pass


TOKEN_RE = re.compile(rb'\s*(?:(\()|(\))|"((?:\\.|[^"\\])*)"|([^\s()"]+))')


def tokenize(pieces: list) -> list:
    """pieces: alternanza di bytes (testo della riga) e Literal. Ritorna lista annidata di token."""
    stack: list[list] = [[]]
    for piece in pieces:
        if isinstance(piece, Literal):
            stack[-1].append(piece)
            continue
        pos = 0
        while pos < len(piece):
            m = TOKEN_RE.match(piece, pos)
            if not m or m.end() == pos:
                break
            pos = m.end()
            if m.group(1):
                stack.append([])
            elif m.group(2):
                if len(stack) == 1:
                    raise ProtocolError("parentesi non bilanciate")
                lst = stack.pop()
                stack[-1].append(lst)
            elif m.group(3) is not None:
                stack[-1].append(re.sub(rb"\\(.)", rb"\1", m.group(3)).decode("utf-8", "replace"))
            elif m.group(4):
                stack[-1].append(m.group(4).decode("utf-8", "replace"))
    if len(stack) != 1:
        raise ProtocolError("parentesi non bilanciate")
    return stack[0]


def _astr(tok) -> str:
    if isinstance(tok, Literal):
        return bytes(tok).decode("utf-8", "replace")
    if isinstance(tok, list):
        raise ProtocolError("atteso stringa")
    return tok


def norm_mailbox(name: str) -> str:
    name = imap_utf7_decode(name).strip("/")
    if not name or len(name)>1024 or any(ord(c)<32 for c in name):
        raise ProtocolError("nome cartella non valido")
    return "INBOX" if name.upper() == "INBOX" else name


def _match(pattern: str, name: str) -> bool:
    if len(pattern)>1024 or pattern.count("*")+pattern.count("%")>8:
        raise ProtocolError("pattern troppo lungo")
    rx = "^" + "".join(".*" if c == "*" else "[^/]*" if c == "%" else re.escape(c) for c in pattern) + "$"
    return re.match(rx, name, re.I if name.upper().startswith("INBOX") else 0) is not None


# ----------------------------------------------------------------------
# Accesso al DB (sincrono, eseguito in thread)

def parse_internal_date(s: str):
    try:
        return datetime.strptime(s.strip(), "%d-%b-%Y %H:%M:%S %z")
    except ValueError:
        return None


# ----------------------------------------------------------------------

class Session:
    def __init__(self, reader, writer, tls_ctx: ssl.SSLContext | None, is_tls: bool):
        self.identity=None
        self.r = reader
        self.w = writer
        self.tls_ctx = tls_ctx
        self.is_tls = is_tls
        self.state = "nonauth"
        self.selected: str | None = None
        self.peer = writer.get_extra_info("peername")

    async def send(self, line: str | bytes):
        if isinstance(line, str):
            line = line.encode("utf-8")
        self.w.write(line + b"\r\n")
        await self.w.drain()

    def caps(self) -> str:
        c = ["IMAP4rev1", "LITERAL+", "IDLE", "NAMESPACE", "ID", "UIDPLUS", "UNSELECT", "ENABLE",
             "SPECIAL-USE", "CHILDREN"]
        if self.state == "nonauth":
            if not self.is_tls and self.tls_ctx is not None:
                c.append("STARTTLS")
            c.append("AUTH=PLAIN" if self.is_tls else "LOGINDISABLED")
        return " ".join(c)

    async def read_command(self):
        pieces: list = []
        total = 0
        while True:
            line = await self.r.readline()
            if not line:
                return None
            if len(line) > MAX_LINE:
                raise ProtocolError("riga troppo lunga")
            line = line.rstrip(b"\r\n")
            m = re.search(rb"\{(\d+)(\+?)\}$", line)
            if not m:
                pieces.append(line)
                return pieces
            n = int(m.group(1))
            total += n+len(line)
            if self.state=="nonauth" and total>4096:
                raise ProtocolError("literal troppo grande")
            if total > MAX_APPEND:
                raise ProtocolError("messaggio troppo grande")
            pieces.append(line[: m.start()])
            if not m.group(2):
                await self.send("+ pronto")
            pieces.append(Literal(await self.r.readexactly(n)))

    async def run(self):
        await self.send(f"* OK [CAPABILITY {self.caps()}] Mail Archive IMAP (deposito) pronto")
        while True:
            try:
                pieces = await asyncio.wait_for(self.read_command(), timeout=1800)
            except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError):
                return
            except ProtocolError as e:
                await self.send(f"* BAD {e}")
                return
            if pieces is None:
                return
            try:
                toks = tokenize(pieces)
            except ProtocolError as e:
                await self.send(f"* BAD {e}")
                continue
            if len(toks) < 2 or not isinstance(toks[0], str) or not isinstance(toks[1], str):
                await self.send("* BAD comando non valido")
                continue
            tag, cmd, args = toks[0], toks[1].upper(), toks[2:]
            try:
                if await self.dispatch(tag, cmd, args) == "logout":
                    return
            except PermissionError:
                await self.send(f"{tag} NO Accesso revocato")
            except ProtocolError as e:
                await self.send(f"{tag} BAD {e}")
            except Exception as e:  # noqa: BLE001
                log.exception("errore comando %s", cmd)
                await self.send(f"{tag} NO operazione fallita")

    # ------------------------------------------------------------------
    async def dispatch(self, tag, cmd, args):
        loop = asyncio.get_running_loop()
        run=self.call

        if cmd == "CAPABILITY":
            await self.send(f"* CAPABILITY {self.caps()}")
            return await self.send(f"{tag} OK CAPABILITY completato")
        if cmd == "NOOP" or cmd == "CHECK":
            return await self.send(f"{tag} OK {cmd} completato")
        if cmd == "LOGOUT":
            await self.send("* BYE arrivederci")
            await self.send(f"{tag} OK LOGOUT completato")
            return "logout"
        if cmd == "ID":
            await self.send('* ID ("name" "mailarchive")')
            return await self.send(f"{tag} OK ID completato")
        if cmd == "STARTTLS":
            if self.is_tls or self.tls_ctx is None:
                return await self.send(f"{tag} BAD STARTTLS non disponibile")
            await self.send(f"{tag} OK avvio TLS")
            await self.w.start_tls(self.tls_ctx)
            self.is_tls = True
            return None

        if self.state == "nonauth":
            if not self.is_tls:
                return await self.send(f"{tag} NO TLS required")
            if cmd == "LOGIN":
                if len(args) < 2:
                    raise ProtocolError("LOGIN richiede utente e password")
                return await self._login(tag, _astr(args[0]), _astr(args[1]))
            if cmd == "AUTHENTICATE":
                if not args or str(args[0]).upper() != "PLAIN":
                    return await self.send(f"{tag} NO meccanismo non supportato")
                if len(args) > 1:
                    resp = _astr(args[1])
                else:
                    await self.send("+ ")
                    resp = (await self.r.readline()).decode().strip()
                try:
                    parts = base64.b64decode(resp).split(b"\x00")
                    user, pw = parts[1].decode(), parts[2].decode()
                except Exception:  # noqa: BLE001
                    return await self.send(f"{tag} BAD credenziali non decodificabili")
                return await self._login(tag, user, pw)
            return await self.send(f"{tag} NO autenticazione richiesta")

        if cmd == "ENABLE":
            await self.send("* ENABLED")
            return await self.send(f"{tag} OK ENABLE completato")
        if cmd == "NAMESPACE":
            await self.send('* NAMESPACE (("" "/")) NIL NIL')
            return await self.send(f"{tag} OK NAMESPACE completato")
        if cmd in ("LIST", "LSUB", "XLIST"):
            if len(args) < 2:
                raise ProtocolError("argomenti mancanti")
            ref, pat = _astr(args[0]) if not isinstance(args[0], list) else "", _astr(args[-1])
            pattern = imap_utf7_decode(ref + pat)
            if pattern == "":
                await self.send(f'* {cmd} (\\Noselect) "/" ""')
                return await self.send(f"{tag} OK {cmd} completato")
            names = ["INBOX"] + await run("folders")
            children = {n.rsplit("/", 1)[0] for n in names if "/" in n}
            for n in names:
                if _match(pattern, n):
                    flag = "\\HasChildren" if n in children else "\\HasNoChildren"
                    await self.send(f'* {cmd} ({flag}) "/" {imap_quote(_enc(n))}')
            return await self.send(f"{tag} OK {cmd} completato")
        if cmd in ("SUBSCRIBE", "UNSUBSCRIBE"):
            return await self.send(f"{tag} OK {cmd} completato")
        if cmd == "CREATE":
            name = norm_mailbox(_astr(args[0]))
            if name == "INBOX":
                return await self.send(f"{tag} NO INBOX esiste già")
            # crea anche le cartelle intermedie
            segs = name.split("/")
            for i in range(1, len(segs) + 1):
                await run("create", "/".join(segs[:i]))
            return await self.send(f"{tag} OK CREATE completato")
        if cmd == "DELETE":
            name = norm_mailbox(_astr(args[0]))
            if name == "INBOX":
                return await self.send(f"{tag} NO impossibile eliminare INBOX")
            await run("delete", name)
            return await self.send(f"{tag} OK DELETE completato (le email archiviate restano)")
        if cmd == "RENAME":
            old, new = norm_mailbox(_astr(args[0])), norm_mailbox(_astr(args[1]))
            if "INBOX" in (old, new):
                return await self.send(f"{tag} NO operazione non consentita su INBOX")
            await run("rename", old, new)
            return await self.send(f"{tag} OK RENAME completato")
        if cmd == "STATUS":
            name = norm_mailbox(_astr(args[0]))
            if not await self._exists(name):
                return await self.send(f"{tag} NO cartella inesistente")
            items = [str(x).upper() for x in (args[1] if len(args) > 1 and isinstance(args[1], list) else [])]
            uidnext = await run("uidnext")
            vals = {"MESSAGES": 0, "RECENT": 0, "UNSEEN": 0, "UIDNEXT": uidnext, "UIDVALIDITY": UIDVALIDITY}
            out = " ".join(f"{k} {vals[k]}" for k in items if k in vals)
            await self.send(f"* STATUS {imap_quote(_enc(name))} ({out})")
            return await self.send(f"{tag} OK STATUS completato")
        if cmd in ("SELECT", "EXAMINE"):
            name = norm_mailbox(_astr(args[0]))
            if not await self._exists(name):
                self.selected, self.state = None, "auth"
                return await self.send(f"{tag} NO cartella inesistente")
            uidnext = await run("uidnext")
            self.selected, self.state = name, "selected"
            await self.send("* FLAGS (\\Answered \\Flagged \\Deleted \\Seen \\Draft)")
            await self.send("* OK [PERMANENTFLAGS (\\Seen \\Flagged)] flag")
            await self.send("* 0 EXISTS")
            await self.send("* 0 RECENT")
            await self.send(f"* OK [UIDVALIDITY {UIDVALIDITY}] UID validi")
            await self.send(f"* OK [UIDNEXT {uidnext}] prossimo UID")
            mode = "READ-ONLY" if cmd == "EXAMINE" else "READ-WRITE"
            return await self.send(f"{tag} OK [{mode}] {cmd} completato")
        if cmd == "APPEND":
            return await self._append(tag, args)
        if cmd == "IDLE":
            await self.send("+ in attesa")
            while True:
                line = await self.r.readline()
                if not line or line.strip().upper() == b"DONE":
                    break
            return await self.send(f"{tag} OK IDLE terminato")

        if self.state != "selected":
            return await self.send(f"{tag} BAD nessuna cartella selezionata")
        if cmd in ("CLOSE", "UNSELECT"):
            self.selected, self.state = None, "auth"
            return await self.send(f"{tag} OK {cmd} completato")
        if cmd == "EXPUNGE":
            return await self.send(f"{tag} OK EXPUNGE completato")
        if cmd == "SEARCH" or (cmd == "UID" and args and str(args[0]).upper() == "SEARCH"):
            await self.send("* SEARCH")
            return await self.send(f"{tag} OK SEARCH completato")
        if cmd in ("FETCH", "STORE") or cmd == "UID":
            # la cartella è sempre vuota: nessun messaggio da restituire
            return await self.send(f"{tag} OK {cmd} completato")
        if cmd in ("COPY", "MOVE"):
            return await self.send(f"{tag} NO nessun messaggio da copiare")
        return await self.send(f"{tag} BAD comando sconosciuto")

    def lookup(self,user,pw):
        with self.registry() as c:
            return c.execute("SELECT id,deposit_hash FROM members WHERE login=%s AND enabled AND deposit_hash=%s",
                             (user.lower(),self.digest(pw))).fetchone()

    def active(self):
        with self.registry() as c:
            return c.execute("SELECT 1 FROM members WHERE id=%s AND enabled AND deposit_hash=%s",
                (self.identity["id"],self.identity["deposit_hash"])).fetchone()

    async def call(self,op,*args,**kwargs):
        if not await asyncio.to_thread(self.active):
            raise PermissionError("Accesso revocato")
        uid=self.identity["id"]
        sock=f"/run/archives/{uid}/api"
        async with httpx.AsyncClient(transport=httpx.AsyncHTTPTransport(uds=sock),timeout=600) as client:
            response=await client.post("http://archive/private/deposit/"+op,
                headers={"x-internal":self.derive(uid,"deposit")},**(kwargs or {"json":list(args)}))
            return response.raise_for_status().json()

    async def _login(self, tag, user, pw):
        self.identity=await asyncio.to_thread(self.lookup,user,pw)
        ok=self.identity is not None
        if not ok:
            await asyncio.sleep(2)
            log.warning("login IMAP fallito da %s", self.peer)
            return await self.send(f"{tag} NO [AUTHENTICATIONFAILED] credenziali non valide")
        self.state = "auth"
        return await self.send(f"{tag} OK [CAPABILITY {self.caps()}] accesso eseguito")

    async def _exists(self, name: str) -> bool:
        if name == "INBOX":
            return True
        loop = asyncio.get_running_loop()
        return name in await self.call("folders")

    async def _append(self, tag, args):
        if len(args) < 2:
            raise ProtocolError("APPEND richiede cartella e messaggio")
        name = norm_mailbox(_astr(args[0]))
        if not await self._exists(name):
            return await self.send(f"{tag} NO [TRYCREATE] cartella inesistente")
        data = args[-1]
        if not isinstance(data, Literal):
            raise ProtocolError("messaggio atteso come literal")
        flags, idate = [], None
        for a in args[1:-1]:
            if isinstance(a, list):
                flags = [str(x).lower() for x in a]
            elif isinstance(a, str):
                idate = parse_internal_date(a)
        loop = asyncio.get_running_loop()
        uid=await self.call("append",content=bytes(data),params=dict(folder=name,
            seen=int("\\seen" in flags),flag=int("\\flagged" in flags),date=idate.isoformat() if idate else ""))
        log.info("APPEND %s: %d byte archiviati", name, len(data))
        return await self.send(f"{tag} OK [APPENDUID {UIDVALIDITY} {uid}] APPEND completato: archiviato")


def _enc(name: str) -> str:
    from .util import imap_utf7_encode

    return imap_utf7_encode(name)


# ----------------------------------------------------------------------


async def start(registry,digest,derive):
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain("/certs/fullchain.pem","/certs/privkey.pem")
    def handler(secure):
        async def serve(reader,writer):
            session=Session(reader,writer,tls,secure)
            session.registry,session.digest,session.derive=registry,digest,derive
            try:
                await session.run()
            finally:
                writer.close()
        return serve
    return [await asyncio.start_server(handler(secure),"0.0.0.0",port,ssl=tls if secure else None,
            limit=MAX_LINE*2) for secure,port in ((True,1993),(False,1143))]
