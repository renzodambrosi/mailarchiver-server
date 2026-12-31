"""Client IMAP verso account remoti: sincronizzazione e cancellazione delle email già archiviate."""
from __future__ import annotations

import hashlib
import imaplib
import logging
import re
import socket
import ssl
import time
from datetime import date, datetime, timedelta, timezone

from . import db, oauth, exchange
from .jobs import JobCtx, Cancelled, retention_snapshot
from .store import adopt_original, normalize_msgid, store_message, verify_email
from .util import decrypt, encrypt, imap_quote, imap_utf7_decode

log = logging.getLogger(__name__)
imaplib._MAXLINE = 10_000_000
imaplib.Commands.setdefault("MOVE", ("SELECTED",))
imaplib.Commands.setdefault("ID", ("NONAUTH", "AUTH", "SELECTED"))

LIST_RE = re.compile(rb'^\((?P<flags>[^)]*)\)\s+(?P<delim>"(?:\\.|[^"])*"|NIL)\s+(?P<name>.*)$')
TRASH_NAMES = {"trash", "deleted items", "deleted messages", "posta eliminata", "cestino", "elementi eliminati",
               "[gmail]/trash", "[gmail]/cestino"}

PROVIDERS = {
    "gmail": {"host": "imap.gmail.com", "port": 993},
    "office365": {"host": "outlook.office365.com", "port": 993},
}


def _unquote(b: bytes) -> bytes:
    b = b.strip()
    if b.startswith(b'"') and b.endswith(b'"'):
        b = b[1:-1].replace(b'\\"', b'"').replace(b"\\\\", b"\\")
    return b


def load_account(account_id: int) -> dict:
    with db.conn() as c:
        acc = c.execute("SELECT * FROM accounts WHERE id=%s", (account_id,)).fetchone()
    if not acc:
        raise KeyError(f"account {account_id} inesistente")
    acc["secret"] = decrypt(acc.get("secret_enc")) or {}
    acc["oauth"] = decrypt(acc.get("oauth_enc"))
    return acc


class ImapRefused(RuntimeError):
    """The server answered NO or BAD: often temporary, as with Gmail during long jobs."""


TEMPORARY = (ImapRefused, imaplib.IMAP4.error, OSError)
RETRY_DELAYS = (5, 60, 300, 900, 1800) + (3600,)*24


def server_text(data) -> str:
    return " ".join(x.decode("utf-8","replace") for x in data or [] if isinstance(x,bytes))[:300]


def reason(exc) -> str:
    detail=exc.args[0] if exc.args else ""
    return server_text([detail]) if isinstance(detail,bytes) else str(exc) or type(exc).__name__


class Patience:
    """Repeat an operation when the server refuses it or drops the connection, waiting longer each time."""
    def __init__(self, ctx, r, label, status):
        self.ctx, self.r, self.label, self.status = ctx, r, label, status
        self.failures = 0  # consecutive: reset it when work really advances

    def reconnect(self, exc, where=None):
        """Wait, connect again and reopen where=(folder, uidvalidity, readonly)."""
        while True:
            if self.failures>=len(RETRY_DELAYS):
                raise RuntimeError(reason(exc)) from exc
            delay=RETRY_DELAYS[self.failures]
            self.failures+=1
            when=f"{delay} secondi" if delay<60 else f"{delay//60} minuti"
            self.ctx.log(f"{self.label}: {reason(exc)}. Nuovo tentativo tra {when}")
            self.ctx.update(message=f"{self.status()}, in attesa del server, nuovo tentativo tra {when}",force=True)
            mark=time.monotonic()
            try:
                while time.monotonic()-mark<delay:
                    self.ctx.check_cancel()
                    time.sleep(min(1,delay))
                self.r.selected=where
                self.r.resume()
                self.ctx.log(f"{self.label}: collegamento ripristinato")
                return
            except TEMPORARY as again:
                exc=again
            finally:
                self.ctx.started+=time.monotonic()-mark

    def refresh(self, where):
        """Renew a long-lived connection before the server drops it."""
        if self.r.stale():
            self.ctx.log(f"{self.label}: rinnovo periodico della connessione IMAP")
            self.r.selected=where
            self(self.r.resume,where)

    def __call__(self, op, where=None, refusals=None):
        """With refusals, give up when a working connection keeps refusing the same operation."""
        refused=0
        while True:
            try:
                return op()
            except TEMPORARY as exc:
                refused+=isinstance(exc,ImapRefused)
                if refusals and refused>=refusals:
                    raise
                self.reconnect(exc,where)


class Remote:
    def __init__(self, acc: dict):
        self.acc = acc
        self.M: imaplib.IMAP4 | None = None
        self.caps: set[str] = set()
        self.is_gmail = acc["provider"] == "gmail" or acc["host"].endswith("gmail.com")

    # ------------------------------------------------------------------
    def connect(self):
        a = self.acc
        if a["auth_type"] not in ("password","oauth2_ms","scram","external"):
            raise ValueError("Scegli password oppure OAuth2 Microsoft")
        ctx = ssl.create_default_context()
        if not a.get("tls_verify", True):
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        from .connections import load_certificate,scram
        if a["auth_type"]=="external":
            load_certificate(ctx,a["secret"])
        if a.get("plain_imap"):
            import os
            if os.environ.get("ALLOW_INSECURE_IMAP")!="true" or a["auth_type"] not in ("password","scram"):
                raise ValueError("Connessione senza TLS non consentita")
            M=imaplib.IMAP4(a["host"],a["port"],timeout=300)
        elif a["use_ssl"]:
            M = imaplib.IMAP4_SSL(a["host"], a["port"], ssl_context=ctx, timeout=300)
        else:
            M = imaplib.IMAP4(a["host"], a["port"], timeout=300)
            M.starttls(ssl_context=ctx)
        if a["auth_type"]=="external":
            M.authenticate("EXTERNAL",lambda _:a["username"].encode())
        elif a["auth_type"]=="scram":
            scram(M,a["username"],a["secret"].get("password",""))
        elif a["auth_type"] == "oauth2_ms":
            token = self._access_token()
            auth = f"user={a['username']}\x01auth=Bearer {token}\x01\x01".encode()
            M.authenticate("XOAUTH2", lambda _: auth)
        else:
            M.login(a["username"], a["secret"].get("password", ""))
        self.M = M
        self.connected = time.monotonic()
        typ, dat = M.capability()
        self.caps = set(dat[0].decode().upper().split()) if dat and dat[0] else set(M.capabilities)
        return self

    def _access_token(self) -> str:
        tok = self.acc.get("oauth")
        if not tok:
            raise RuntimeError("account non autorizzato: esegui l'accesso Microsoft dalla pagina Account")
        if tok.get("expires_at", 0) < time.time():
            tok = oauth.refresh(tok)
            with db.conn() as c:
                c.execute("UPDATE accounts SET oauth_enc=%s WHERE id=%s", (encrypt(tok), self.acc["id"]))
                c.commit()
            self.acc["oauth"] = tok
        return tok["access_token"]

    def stale(self) -> bool:
        from .config import settings

        limit = settings.imap_reconnect_minutes*60
        return limit>0 and time.monotonic()-self.connected>=limit

    def resume(self):
        self.close()
        current=load_account(self.acc["id"])
        if any(current[k]!=self.acc[k] for k in ("host","port","username","provider","auth_type","use_ssl","plain_imap","tls_verify")):
            raise RuntimeError("Configurazione IMAP cambiata")
        self.acc=current
        self.connect()
        if getattr(self,"selected",None):
            folder,uv,readonly=self.selected
            if not uv or self.select(folder,readonly)!=uv:
                raise RuntimeError("UIDVALIDITY cambiata")

    def close(self):
        if self.M is not None:
            try:
                if self.M.state == "SELECTED":
                    self.M.unselect()
            except Exception:  # noqa: BLE001
                pass
            try:
                self.M.logout()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    def folders(self) -> list[dict]:
        typ, data = self.M.list()
        out = []
        for item in data or []:
            if item is None:
                continue
            if isinstance(item, tuple):
                line, name = item[0], item[1]
                m = LIST_RE.match(line.rsplit(b"{", 1)[0] + b'""')
            else:
                m = LIST_RE.match(item)
                name = _unquote(m.group("name")) if m else None
            if not m or name is None:
                continue
            flags = {f.lower() for f in m.group("flags").decode(errors="replace").split()}
            delim = _unquote(m.group("delim")).decode() if m.group("delim") != b"NIL" else "/"
            raw = name.decode("utf-8", "replace")
            out.append({"raw": raw, "name": imap_utf7_decode(raw), "delim": delim or "/", "flags": flags})
        return out

    def select(self, folder_raw: str, readonly=True) -> int:
        typ, data = self.M.select(imap_quote(folder_raw), readonly=readonly)
        if typ != "OK":
            raise ImapRefused(f"SELECT {folder_raw} fallita: {server_text(data)}")
        uv = self.M.untagged_responses.get("UIDVALIDITY", [b"0"])
        try:
            value=int(uv[-1])
        except (TypeError, ValueError):
            value=0
        self.selected=folder_raw,value,readonly
        return value

    def uid_search(self, *criteria) -> list[int]:
        typ, data = self.M.uid("SEARCH", *criteria)
        if typ != "OK":
            raise ImapRefused(f"SEARCH fallita: {server_text(data)}")
        return [int(x) for x in b" ".join(d for d in data if d).split()]

    def fetch(self, uids: list[int], items: str) -> list[dict]:
        if not uids:
            return []
        typ, data = self.M.uid("FETCH", ",".join(map(str, uids)), items)
        if typ != "OK":
            raise ImapRefused(f"FETCH fallita: {server_text(data)}")
        res: list[dict] = []
        for part in data or []:
            if isinstance(part, tuple):
                res.append({"meta": part[0], "body": part[1]})
            elif isinstance(part, bytes) and part not in (b")", b""):
                if re.match(rb"^\d+ \(", part) or not res:
                    res.append({"meta": part, "body": None})
                else:
                    res[-1]["meta"] += part
        for r in res:
            meta = r["meta"]
            m = re.search(rb"UID (\d+)", meta)
            r["uid"] = int(m.group(1)) if m else None
            m = re.search(rb"FLAGS \(([^)]*)\)", meta)
            r["flags"] = m.group(1).decode(errors="replace").split() if m else []
            m = re.search(rb"X-GM-MSGID (\d+)", meta)
            r["gm_msgid"] = int(m.group(1)) if m else None
            m = re.search(rb"X-GM-LABELS \((.*?)\)(?: [A-Z]|\)?$|\s+[A-Z])", meta)
            r["labels"] = _parse_labels(m.group(1)) if m else []
            r["internal_date"] = None
            t = imaplib.Internaldate2tuple(meta)
            if t:
                r["internal_date"] = datetime.fromtimestamp(time.mktime(t), tz=timezone.utc)
        return [r for r in res if r["uid"] is not None]

    def trash_folder(self, folders: list[dict]) -> dict | None:
        for f in folders:
            if "\\trash" in f["flags"]:
                return f
        for f in folders:
            if f["name"].lower() in TRASH_NAMES or f["name"].lower().split(f["delim"])[-1] in TRASH_NAMES:
                return f
        return None

    def all_mail_folder(self, folders: list[dict]) -> dict | None:
        for f in folders:
            if "\\all" in f["flags"]:
                return f
        for f in folders:
            if f["name"].lower() in ("[gmail]/all mail", "[gmail]/tutti i messaggi", "[google mail]/all mail"):
                return f
        return None


def _parse_labels(b: bytes) -> list[str]:
    out = []
    for m in re.finditer(rb'"((?:\\.|[^"])*)"|(\S+)', b):
        v = m.group(1) if m.group(1) is not None else m.group(2)
        v = v.replace(b'\\"', b'"').replace(b"\\\\", b"\\")
        out.append(imap_utf7_decode(v.decode("utf-8", "replace")))
    return out


GMAIL_LABEL_MAP = {"\\inbox": "INBOX", "\\sent": "Inviata", "\\draft": "Bozze", "\\important": "Importanti",
                   "\\starred": "Speciali", "\\trash": "Cestino", "\\spam": "Spam"}


CALENDARS = {
        "calendar", "calendario", "calendrier", "kalender", "calendário", "kalendarz",
        "kalendář", "kalendár", "naptár", "takvim", "kalenteri", "ημερολόγιο",
        "календарь", "календар", "календарът", "koledar", "kalendar", "kalendorius",
        "kalendārs", "dagatal", "לוח שנה", "التقويم", "تقویم", "日历",
        "日曆", "カレンダー", "予定表", "일정", "캘린더", "ปฏิทิน",
        "lịch", "lịch biểu"
}


def calendar_folder(acc, f):
    if acc["provider"] != "office365" and acc["host"].lower() not in ("outlook.office365.com", "outlook.office.com"):
        return False
    options = [x.strip() for x in (acc.get("folders_exclude") or "").split(",")]
    for item in options:
        if item.endswith("/*") and len(item)>2:
            name = f["name"].casefold()
            if name == item[:-2].casefold() or name.startswith(item[:-2].casefold()+f["delim"]):
                return True
    return "+Calendar" not in options and ("\\calendar" in f["flags"] or
        f["name"].split(f["delim"],1)[0].lower() in CALENDARS)


def _excluded(acc: dict, f: dict, global_excl: list[str]) -> bool:
    if "\\noselect" in f["flags"] or "\\nonexistent" in f["flags"]:
        return True
    excl = [x.strip() for x in (acc.get("folders_exclude") or "").split(",") if x.strip()] + global_excl
    for e in excl:
        if e.startswith("\\") and e.lower() in f["flags"]:
            return True
        if e.lower() == f["name"].lower():
            return True
    return False


# ----------------------------------------------------------------------
# Sincronizzazione

def test_account(acc: dict) -> list[str]:
    r = Remote(acc).connect()
    try:
        return [f["name"] for f in r.folders()]
    finally:
        r.close()


def _parse_local_dt(v: str | None, tz: str) -> datetime | None:
    """'YYYY-MM-DDTHH:MM' (ora locale del fuso TZ) -> datetime con fuso."""
    if not v:
        return None
    from zoneinfo import ZoneInfo

    d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=ZoneInfo(tz))


def _range_criteria(dt_from: datetime | None, dt_to: datetime | None) -> list[str]:
    """Criteri SEARCH a giorni interi (INTERNALDATE), con un giorno di margine per i fusi orari;
    il filtro esatto all'ora/minuto si fa poi leggendo INTERNALDATE."""
    crit = []
    if dt_from:
        crit += ["SINCE", _imap_date((dt_from - timedelta(days=1)).date())]
    if dt_to:
        crit += ["BEFORE", _imap_date((dt_to + timedelta(days=2)).date())]
    return crit or ["ALL"]


def sync_window(acc,params,cursor,tz):
    dt_from = _parse_local_dt(params.get("date_from"), tz)
    end = params.get("date_to")
    if end and len(end) == 10:
        end += "T23:59:59"
    dt_to = _parse_local_dt(end, tz)
    if dt_to and end[16:17] != ":":
        dt_to += timedelta(seconds=59)  # legacy HH:MM includes the whole minute
    if params.get("scheduled") and acc["sync_days"]==0 and not dt_from and cursor:
        dt_from=cursor-timedelta(hours=1)
    if acc.get("takeout_at") and cursor and not any(params.get(k) for k in ("scheduled","full","date_from","date_to")):
        dt_from=cursor-timedelta(hours=1)
    return dt_from,dt_to


def mark_exact(c, mid, digest, raw, place):
    """Remember that the archive holds the server's exact bytes, so that cleanup need not download them again.
    A Takeout copy is first replaced with the original. True when that happened, None if the contents differ."""
    adopted=False
    try:
        with c.transaction(),c.cursor() as cur:
            row=cur.execute("SELECT raw_sha256 FROM emails WHERE id=%s AND purged_at IS NULL",(mid,)).fetchone()
            if not row:
                return None
            if row["raw_sha256"]!=digest:
                if not adopt_original(cur,mid,raw):
                    raise LookupError
                adopted=True
            cur.execute("""UPDATE email_locations SET verified_sha=%s WHERE email_id=%s AND account_id=%s
                AND folder=%s AND uidvalidity=%s AND uid=%s""",(digest,mid,*place))
    except LookupError:
        return None  # different content: cleanup archives it separately before removing it
    except Exception:  # noqa: BLE001
        log.exception("Comparing message %s with the server",mid)
        return None
    return adopted


def archive_variant(c, mid, digest, raw, place, stamp):
    """Archive separately a server message that shares the Message-ID of an archived one but not its content.
    Its server position moves to the new message, already verified. Returns its id, or None when impossible."""
    try:
        with c.transaction(),c.cursor() as cur:
            old=cur.execute("SELECT seen,flagged FROM emails WHERE id=%s AND purged_at IS NULL FOR UPDATE",(mid,)).fetchone()
            if not old:
                return None
            other,new=store_message(cur,raw,[],internal_date=stamp,flags=dict(old),by_hash=True)
            row=cur.execute("SELECT raw_sha256 FROM emails WHERE id=%s AND purged_at IS NULL",(other,)).fetchone()
            if other==mid or not row or row["raw_sha256"]!=digest or not verify_email(cur,other):
                raise LookupError  # deleted from the archive or stored without its attachments
            if new:
                cur.execute("UPDATE emails SET filters_applied=true WHERE id=%s",(other,))
            # The message already archived never disappears from its folders.
            cur.execute("""INSERT INTO email_locations(email_id,vfolder,source_type,source_path,hidden)
                SELECT DISTINCT email_id,vfolder,source_type,source_path,hidden FROM email_locations WHERE email_id=%s
                AND NOT EXISTS (SELECT 1 FROM email_locations WHERE email_id=%s AND NOT hidden
                    AND (account_id,folder,uidvalidity,uid) IS DISTINCT FROM (%s,%s,%s,%s))""",(mid,mid,*place))
            cur.execute("""UPDATE email_locations SET email_id=%s,verified_sha=%s WHERE email_id=%s AND account_id=%s
                AND folder=%s AND uidvalidity=%s AND uid=%s""",(other,digest,mid,*place))
        return other
    except LookupError:
        return None
    except Exception:  # noqa: BLE001
        log.exception("Archiving another version of message %s",mid)
        return None


def sync_job(ctx: JobCtx):
    from .config import settings

    acc = load_account(ctx.params["account_id"])
    if acc["auth_type"] not in ("password","oauth2_ms","scram","external"):
        raise ValueError("Scegli un metodo di autenticazione supportato prima di collegarti")
    if ctx.params.get("scheduled") and not (acc["enabled"] and acc["sync_minutes"]):
        return {}, "Pianificazione disattivata"
    sync_start=datetime.now(timezone.utc)
    cursor=acc.get("sync_cursor") or acc["last_sync_at"]
    dt_from,dt_to=sync_window(acc,ctx.params,cursor,settings.tz)
    if dt_from and dt_to and dt_from > dt_to:
        raise ValueError("la data iniziale è successiva a quella finale")
    ranged = bool(dt_from or dt_to)
    if ranged:
        from zoneinfo import ZoneInfo

        def show(d):
            return d.astimezone(ZoneInfo(settings.tz)).strftime("%Y-%m-%d %H:%M")
        ctx.log("intervallo (data di ricezione sul server): "
                f"{show(dt_from) if dt_from else 'inizio'} → {show(dt_to) if dt_to else 'oggi'}")
    r = Remote(acc).connect()
    new = dup = err = 0
    processed = 0
    cleaned = skipped = failed_exchange = replaced = 0
    warning=detail=""
    again=Patience(ctx,r,"Sincronizzazione",lambda: f"nuove {new}, già presenti {dup}, errori {err}")
    ctx.on_resume=lambda: again(r.resume,getattr(r,"selected",None))
    try:
        if ctx.params.get("reconcile"):
            from .reconcile import run
            return run(ctx,r,acc)
        if exchange.microsoft(acc):
            exchange.quarantine(acc["id"],ctx)
        folders = r.folders()
        if r.is_gmail:
            allf = r.all_mail_folder(folders)
            targets = [allf] if allf else [f for f in folders if not calendar_folder(acc,f) and not _excluded(acc, f, settings.imap_exclude_folders)]
            if allf:
                ctx.log(f"Gmail: sincronizzo solo '{allf['name']}' (le etichette diventano cartelle)")
        else:
            targets = [f for f in folders if not calendar_folder(acc,f) and not _excluded(acc, f, settings.imap_exclude_folders)]
        plan = []
        total = 0
        for f in targets:
            ctx.check_cancel()
            def look():
                uv = r.select(f["raw"], readonly=True)
                return uv, set(r.uid_search(None, *_range_criteria(dt_from, dt_to)))
            # Si scaricano tutti gli UID presenti sul server ma non ancora noti all'archivio: così
            # un'email eliminata completamente dall'archivio viene riscaricata, mentre una nel
            # cestino locale (che conserva la posizione cartella/UID) non viene riscaricata.
            uv, server_uids = again(look,refusals=3)
            with db.conn() as c:
                if ranged:
                    known = {row["uid"] for row in c.execute(
                        """SELECT uid FROM email_locations WHERE account_id=%s AND folder=%s AND uidvalidity=%s
                           AND uid = ANY(%s)""", (acc["id"], f["raw"], uv, list(server_uids))).fetchall()}
                else:
                    known = {row["uid"] for row in c.execute(
                        """SELECT uid FROM email_locations WHERE account_id=%s AND folder=%s AND uidvalidity=%s
                           AND uid IS NOT NULL""", (acc["id"], f["raw"], uv)).fetchall()}
            uids = sorted(server_uids - known)
            if ranged and uids:
                # filtro esatto su data e ora di ricezione, leggendo solo INTERNALDATE (veloce)
                keep = []
                for i in range(0, len(uids), 500):
                    ctx.check_cancel()
                    again.refresh((f["raw"],uv,True))
                    for it in again(lambda: r.fetch(uids[i:i + 500], "(UID INTERNALDATE)"),(f["raw"],uv,True),6):
                        d = it["internal_date"]
                        if d and (not dt_from or d >= dt_from) and (not dt_to or d <= dt_to):
                            keep.append(it["uid"])
                uids = sorted(keep)
            plan.append((f, uv, uids))
            total += len(uids)
        ctx.update(total=total, progress=0, message=f"{total} messaggi da scaricare", force=True)

        for f, uv, uids in plan:
            if not uv or again(lambda: r.select(f["raw"], readonly=True),refusals=3)!=uv:
                raise RuntimeError("UIDVALIDITY cambiata")
            ctx.log(f"cartella {f['name']}: {len(uids)} nuovi")
            items = "(UID FLAGS INTERNALDATE BODY.PEEK[]" + (" X-GM-LABELS X-GM-MSGID)" if r.is_gmail else ")")
            for i in range(0, len(uids), 25):
                ctx.check_cancel()
                again.refresh((f["raw"],uv,True))
                chunk = uids[i:i + 25]
                fetched = again(lambda: r.fetch(chunk, items),(f["raw"],uv,True),6)
                if set(chunk) != {it["uid"] for it in fetched if it["body"] is not None}:
                    err += 1
                    ctx.log("Risposta IMAP incompleta, pulizia sospesa")
                with db.conn() as c:
                    for it in fetched:
                        if it["body"] is None:
                            continue
                        if r.is_gmail and it["labels"]:
                            vfs = [f"{acc['name']}/{GMAIL_LABEL_MAP.get(l.lower(), l)}" for l in it["labels"]]
                        elif r.is_gmail:
                            vfs = [f"{acc['name']}/Archivio"]
                        else:
                            vfs = [f"{acc['name']}/{f['name'].replace(f['delim'], '/')}"]
                        locs = [{"vfolder": v, "source_type": "imap", "account_id": acc["id"], "folder": f["raw"],
                                 "source_path":"imap-path:"+v[len(acc["name"])+1:], "uidvalidity": uv, "uid": it["uid"], "internal_date": it["internal_date"]}
                                for v in vfs]
                        if exchange.microsoft(acc) and not exchange.recover(r,it):
                            err+=1
                            failed_exchange+=1
                            if failed_exchange<=20:
                                ctx.log(f"Exchange non ha fornito il messaggio UID {it['uid']}, verrà ritentato")
                            continue
                        flags = {"seen": "\\Seen" in it["flags"], "flagged": "\\Flagged" in it["flags"]}
                        try:
                            with c.transaction(), c.cursor() as cur:
                                mid, is_new = store_message(cur, it["body"], locs, internal_date=it["internal_date"],
                                                          flags=flags)
                                if is_new:
                                    cur.execute('UPDATE emails SET intake=%s WHERE id=%s',(ctx.id,mid))
                            new += is_new
                            dup += not is_new
                            replaced += bool(mark_exact(c,mid,hashlib.sha256(it["body"]).hexdigest(),it["body"],
                                                        (acc["id"],f["raw"],uv,it["uid"])))
                        except Exception as e:  # noqa: BLE001
                            err += 1
                            ctx.log(f"ERRORE uid {it['uid']} in {f['name']}: {e}")
                    c.execute(
                        """INSERT INTO account_folders(account_id, name, uidvalidity, last_uid) VALUES (%s,%s,%s,%s)
                           ON CONFLICT (account_id, name) DO UPDATE SET uidvalidity=EXCLUDED.uidvalidity,
                           last_uid=GREATEST(CASE WHEN account_folders.uidvalidity=EXCLUDED.uidvalidity
                                                  THEN account_folders.last_uid ELSE 0 END, EXCLUDED.last_uid)""",
                        (acc["id"], f["raw"], uv, max(chunk)),
                    )
                    c.commit()
                ctx.bytes+=sum(len(it["body"] or b"") for it in fetched)
                processed += len(chunk)
                again.failures=0
                ctx.messages=processed
                ctx.update(progress=processed, message=f"nuove {new}, già presenti {dup}, errori {err}")
        if replaced:
            ctx.log(f"Sincronizzazione: {replaced} copie Takeout sostituite in archivio con l’originale del server")
        scope="automatic" if ctx.params.get("scheduled") else "manual"
        permitted=ctx.params.get("retention")==retention_snapshot(acc)
        if not err and acc["enabled"] and acc["retention_days"] and acc["retention_scope"] in ("all",scope) and not permitted:
            warning="Regole cambiate, pulizia sospesa"
            skipped+=1
        if not err and acc["enabled"] and acc["retention_days"] and acc["retention_scope"] in ("all",scope) and permitted:
            try:
                cleaned, skipped = retain(ctx, r, acc, targets, r.trash_folder(folders))
                if n:=getattr(ctx,"unlinked",0):
                    warning=f"{n} email vecchie sul server non collegate all’archivio, avvia una sincronizzazione con «Tutto»"
            except Cancelled:
                raise
            except Exception as exc:
                cleaned,skipped=getattr(ctx,"retained",(0,0))
                skipped+=1
                warning="Pulizia IMAP interrotta"
                detail=f"{warning}: {exc}"
                ctx.log(detail)
        with db.conn() as c:
            if not err and not dt_to:
                c.execute("UPDATE accounts SET sync_cursor=%s,last_sync_at=now(),last_error=NULL WHERE id=%s",(sync_start,acc["id"]))
            if failed_exchange:
                warning=detail=f"Exchange: {failed_exchange} messaggi da ritentare"
                ctx.log(warning)
                if failed_exchange>20:
                    ctx.log(f"Exchange: altri {failed_exchange-20} avvisi omessi")
            if warning:
                c.execute("UPDATE accounts SET last_error=%s WHERE id=%s",((detail or warning)[:1000],acc["id"]))
            c.commit()
    except Exception as e:
        with db.conn() as c:
            c.execute("UPDATE accounts SET last_error=%s WHERE id=%s", (str(e)[:1000], acc["id"]))
            c.commit()
        raise
    finally:
        r.close()
    moved=cleaned if acc["retention_mode"]=="trash" else 0
    summary=f"nuove {new}, già presenti {dup}, errori {err}"
    if cleaned or skipped:
        summary+=f" · cestino IMAP {moved}, eliminate definitivamente {cleaned-moved}, saltate {skipped}"
    if warning:
        summary+=" · "+warning
    return dict(new=new,duplicates=dup,errors=err,cleaned=cleaned,exchange_failed=failed_exchange,warning=warning,moved_to_trash=moved,
                permanently_deleted=cleaned-moved,cleanup_skipped=skipped),summary



# ----------------------------------------------------------------------
# Cancellazione dal server delle email archiviate

def _imap_date(d: date) -> str:
    return d.strftime("%d-%b-%Y") if d else ""


def _resolve_targets(ctx: JobCtx) -> list[dict]:
    from .search import resolve_ids

    p = ctx.params
    with db.conn() as c:
        if p.get("email_ids"):
            ids = [int(x) for x in p["email_ids"]]
        elif p.get("search"):
            ids = resolve_ids(p["search"])
        elif p.get("date_from") or p.get("date_to"):
            cond, args = [], []
            if p.get("date_from"):
                cond.append("date >= %s::date")
                args.append(p["date_from"])
            if p.get("date_to"):
                cond.append("date < %s::date + 1")
                args.append(p["date_to"])
            ids = [r["id"] for r in c.execute(f"SELECT id FROM emails WHERE {' AND '.join(cond)}", args).fetchall()]
        else:
            raise ValueError("nessun criterio di selezione")
        if not ids:
            return []
        return c.execute("SELECT id, msgid_norm, raw_sha256, purged_at FROM emails WHERE id = ANY(%s)",
                         (ids,)).fetchall()


def delete_job(ctx: JobCtx):
    p = ctx.params
    dry = bool(p.get("dry_run", True))
    mode = p.get("mode", "trash")
    acc = load_account(p["account_id"])
    targets = _resolve_targets(ctx)
    ctx.log(f"{len(targets)} email archiviate selezionate (modalità {'SIMULAZIONE' if dry else mode})")
    if not targets:
        return {"matched": 0, "folders": {}}, "nessuna email selezionata"

    delete_local = bool(p.get("delete_local"))
    purged = sum(1 for t in targets if t["purged_at"])
    if purged:
        targets = [t for t in targets if not t["purged_at"]]
        ctx.log(f"Escluse {purged} email senza copia locale completa")
    if not dry:
        ok = []
        with db.conn() as c, c.cursor() as cur:
            for i, t in enumerate(targets):
                if not cur.execute("SELECT 1 FROM stripped_messages WHERE email_id=%s",(t["id"],)).fetchone() and (t["purged_at"] or verify_email(cur, t["id"])):
                    ok.append(t)
                else:
                    ctx.log(f"email {t['id']} NON verificata: esclusa dalla cancellazione")
                if i % 200 == 0:
                    ctx.update(message=f"verifica integrità archivio {i}/{len(targets)}")
        targets = ok

    by_msgid: dict[str, list[int]] = {}
    by_sha: dict[str, int] = {}
    for t in targets:
        if t["msgid_norm"]:
            by_msgid.setdefault(t["msgid_norm"], []).append(t["id"])
        by_sha[t["raw_sha256"]] = t["id"]
    ids = [t["id"] for t in targets]
    with db.conn() as c:
        known = c.execute(
            """SELECT email_id, folder, uidvalidity, uid FROM email_locations
               WHERE account_id=%s AND email_id = ANY(%s) AND uid IS NOT NULL AND remote_deleted_at IS NULL""",
            (acc["id"], ids),
        ).fetchall()

    r = Remote(acc).connect()
    result = {"folders": {}, "matched": 0, "deleted": 0, "dry_run": dry, "mode": mode,
              "delete_local": delete_local, "purged_selected": purged}
    matched_emails: set[int] = set()
    try:
        folders = r.folders()
        trash = r.trash_folder(folders)
        if r.is_gmail:
            allf = r.all_mail_folder(folders)
            scan = [allf] if allf else [f for f in folders if "\\noselect" not in f["flags"]]
        else:
            scan = [f for f in folders if not calendar_folder(acc,f) and "\\noselect" not in f["flags"] and "\\nonexistent" not in f["flags"]]
            if mode == "trash" and trash:
                scan = [f for f in scan if f["raw"] != trash["raw"]]
        if not dry and mode == "trash" and not trash:
            raise RuntimeError("cartella Cestino non trovata sul server: usa la modalità 'definitiva'")

        for fi, f in enumerate(scan):
            step=f"Cartella {fi+1}/{len(scan)}: "
            ctx.update(total=len(scan),progress=fi,message=step+"ricerca delle email sul server",force=True)
            uv = r.select(f["raw"], readonly=True)
            cand: set[int] = set()
            if p.get("date_from") or p.get("date_to"):
                # data di ricezione (INTERNALDATE) o data dell'intestazione Date, con margine di 2 giorni
                recv, sent = [], []
                if p.get("date_from"):
                    d = _imap_date(date.fromisoformat(p["date_from"]) - timedelta(days=2))
                    recv += ["SINCE", d]
                    sent += ["SENTSINCE", d]
                if p.get("date_to"):
                    d = _imap_date(date.fromisoformat(p["date_to"]) + timedelta(days=3))
                    recv += ["BEFORE", d]
                    sent += ["SENTBEFORE", d]
                cand |= set(r.uid_search(None, *recv))
                try:
                    cand |= set(r.uid_search(None, *sent))
                except Exception as e:  # noqa: BLE001
                    ctx.log(f"SENTSINCE non supportato dal server ({e}): uso solo la data di ricezione")
            elif len(by_msgid) > 150:
                cand |= set(r.uid_search(None, "ALL"))
            else:
                for mid in by_msgid:
                    q = mid.replace('"', "")
                    if r.is_gmail:
                        cand |= set(r.uid_search(None, "X-GM-RAW", imap_quote(f"rfc822msgid:{q}")))
                    else:
                        cand |= set(r.uid_search(None, "HEADER", "Message-ID", imap_quote(q)))
            for k in known:
                if k["folder"] == f["raw"] and k["uidvalidity"] == uv:
                    cand.add(k["uid"])
            if not cand:
                continue

            matches = []  # (uid, email_id, gm_msgid)
            cand_l = sorted(cand)
            items = "(UID BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)]" + (" X-GM-MSGID)" if r.is_gmail else ")")
            seen=0
            for i in range(0, len(cand_l), 500):
                for it in r.fetch(cand_l[i:i + 500], items):
                    ctx.update(total=len(cand_l),progress=min(seen,len(cand_l)),
                               message=step+f"{seen}/{len(cand_l)} email confrontate con l’archivio")
                    seen+=1
                    hdr = (it["body"] or b"").decode("utf-8", "replace")
                    mm = re.search(r"(?is)message-id:\s*(.*?)\s*$", hdr)
                    mid = normalize_msgid(mm.group(1)) if mm else None
                    if mid and mid not in by_msgid:
                        continue
                    full = r.fetch([it["uid"]], "(UID BODY.PEEK[])")
                    if len(full)==1 and full[0]["uid"]==it["uid"] and full[0]["body"]:
                        h = hashlib.sha256(full[0]["body"]).hexdigest()
                        if h in by_sha:
                            matches.append((it["uid"], by_sha[h], it["gm_msgid"]))
            if not matches:
                continue
            result["folders"][f["name"]] = len(matches)
            result["matched"] += len(matches)
            matched_emails |= {m[1] for m in matches}
            ctx.log(f"{f['name']}: {len(matches)} messaggi corrispondenti all'archivio")

            if not dry:
                deleted = _do_delete(r, f, trash, matches, mode, ctx, uv, step)
                result["deleted"] += deleted
    finally:
        r.close()
    ctx.update(total=len(scan),progress=len(scan),force=True)
    result["emails_found"] = len(matched_emails)
    result["emails_not_found"] = len(targets) - len(matched_emails)
    if delete_local and not dry and matched_emails:
        from .archive import delete_emails

        with db.conn() as c, c.cursor() as cur:
            n, freed = delete_emails(cur, sorted(matched_emails))
            c.commit()
        result["local_deleted"] = n
        ctx.log(f"eliminate definitivamente anche dall'archivio locale: {n} email")
    msg = (f"{'Simulazione: ' if dry else ''}{result['matched']} messaggi sul server corrispondono a "
           f"{len(matched_emails)} email archiviate; {result['emails_not_found']} non trovate sul server")
    if not dry:
        msg += f"; cancellati {result['deleted']}"
        if delete_local:
            msg += f"; eliminate dall'archivio locale {result.get('local_deleted', 0)} (le non trovate sul server restano)"
    elif delete_local:
        msg += f"; con la conferma verranno eliminate per sempre anche dall'archivio locale {len(matched_emails)} email"
    if purged:
        msg += f"; {purged} della selezione sono nel cestino locale"
    return result, msg


def _do_delete(r, f, trash, matches, mode, ctx, expected_uv, step=""):
    if not expected_uv or r.select(f["raw"], readonly=False)!=expected_uv:
        raise RuntimeError("UIDVALIDITY cambiata, cancellazione sospesa")
    if mode not in ("trash","permanent"):
        raise ValueError("Modalità non valida")
    move = mode=="trash" or r.is_gmail
    if (move or r.is_gmail) and (not trash or "MOVE" not in r.caps):
        raise RuntimeError("Servono IMAP MOVE e un cestino")
    if mode=="permanent" and "UIDPLUS" not in r.caps:
        raise RuntimeError("Cancellazione mirata non disponibile senza UIDPLUS")
    if mode=="permanent" and r.is_gmail and any(not item[2] for item in matches):
        raise RuntimeError("Gmail non ha fornito tutti gli identificativi")

    def command(*args):
        if r.M.uid(*args)[0]!="OK":
            raise RuntimeError("Operazione IMAP fallita: "+args[0])

    def remove(ids):
        command("STORE",ids,"+FLAGS.SILENT",r"(\Deleted)")
        command("EXPUNGE",ids)

    for i in range(0,len(matches),100):
        ctx.update(total=len(matches),progress=i,message=step+f"{i}/{len(matches)} email tolte dal server",force=True)
        batch=matches[i:i+100]
        uidset=",".join(str(item[0]) for item in batch)
        with db.conn() as c,c.cursor() as cur:
            ids=sorted({m[1] for m in batch})
            cur.execute("SELECT id FROM emails WHERE id=ANY(%s) ORDER BY id FOR UPDATE",(ids,))
            if not all(verify_email(cur,mid) for mid in ids):
                raise RuntimeError("Copia locale non verificabile")
            if move:
                command("MOVE",uidset,imap_quote(trash["raw"]))
            else:
                remove(uidset)
            # Record each batch at once, so cancelling keeps what was already removed.
            cur.execute("""UPDATE email_locations SET remote_deleted_at=now()
                           WHERE account_id=%s AND folder=%s AND uid=ANY(%s)""",
                        (int(ctx.params["account_id"]),f["raw"],[m[0] for m in batch]))
            c.commit()
    if mode=="permanent" and r.is_gmail:
        r.select(trash["raw"],readonly=False)
        for n,(_,_,gmail_id) in enumerate(matches):
            ctx.update(total=len(matches),progress=n,message=step+f"{n}/{len(matches)} email eliminate dal cestino")
            found=r.uid_search(None,"X-GM-MSGID",str(gmail_id))
            if len(found)!=1:
                raise RuntimeError("Messaggio Gmail non identificabile nel cestino")
            remove(str(found[0]))
    return len(matches)


def retain(ctx, r, acc, targets, trash):
    """Clean up and log why messages are left on the server: as it happens, then totals even if interrupted."""
    reasons={}
    adopted=[]
    variants=[]

    def explain(why):
        ids=reasons[why]
        ctx.note(f"Pulizia IMAP: {len(ids)} saltate, {why}. ID archivio: {', '.join(map(str,ids[:5]))}")

    def milestone(n):
        return str(n).strip("0")=="1"  # 1, 10, 100...

    def skip(why,mid):
        reasons.setdefault(why,[]).append(mid)
        if milestone(len(reasons[why])):
            explain(why)

    try:
        return _retain(ctx,r,acc,targets,trash,skip,adopted,variants)
    finally:
        if variants:
            ctx.note(f"Pulizia IMAP: {len(set(variants))} versioni diverse di email già presenti archiviate a parte")
        if adopted:
            ctx.note(f"Pulizia IMAP: {len(adopted)} copie Takeout sostituite in archivio con l’originale del server")
        for why,ids in reasons.items():
            if not milestone(len(ids)):
                explain(why)


def _retain(ctx, r, acc, targets, trash, skip, adopted, variants):
    """Only act on a matching UID, server age and two identical verified message bodies."""
    move = acc["retention_mode"] == "trash"
    if (move or r.is_gmail) and (not trash or "MOVE" not in r.caps):
        raise RuntimeError("Pulizia sospesa, serve MOVE e una cartella cestino")
    if not move and "UIDPLUS" not in r.caps:
        raise RuntimeError("Per questo account usa il cestino. Eliminazione definitiva non disponibile senza UIDPLUS.")
    limit = datetime.now(timezone.utc) - timedelta(days=acc["retention_days"])
    targets=[f for f in targets if not (trash and f["raw"]==trash["raw"])
             and not {chr(92)+"drafts",chr(92)+"trash"}.intersection(flag.lower() for flag in f.get("flags",()))]
    if not targets:
        return 0,0
    from .protection import options
    with db.conn() as c:
        maximum=options(c)["limit"]

    def unmark(name,uv,present):
        """Forget the removal of messages the server still has at the same position. Returns their UIDs."""
        with db.conn() as c:
            back=[row["uid"] for row in c.execute("""UPDATE email_locations l SET remote_deleted_at=NULL FROM emails e
                WHERE e.id=l.email_id AND e.purged_at IS NULL AND l.account_id=%s AND l.folder=%s AND l.uidvalidity=%s
                AND l.uid=ANY(%s) AND l.internal_date<%s AND l.remote_deleted_at IS NOT NULL RETURNING l.uid""",
                (acc["id"],name,uv,sorted(present),limit)).fetchall()]
            c.commit()
        return set(back)

    # Archived positions can be stale: ask the server which messages it still has.
    pending=[]
    gone=candidates=count=skipped=done=unlinked=0
    again=Patience(ctx,r,"Pulizia IMAP",lambda: f"Pulizia IMAP: {done}/{candidates} email controllate")
    for folder in targets:
        ctx.check_cancel()
        uv=again(lambda: r.select(folder["raw"],readonly=True),refusals=3)
        if not uv:
            continue
        # Messages never linked by a sync, such as those only imported from Takeout, cannot be cleaned up.
        old=set(again(lambda: r.uid_search(None,"BEFORE",_imap_date(limit.date())),(folder["raw"],uv,True),refusals=3))
        if n:=len(unmark(folder["raw"],uv,old)):
            ctx.log(f"Pulizia IMAP: {n} email segnate come tolte sono ancora sul server, vengono riprese")
        with db.conn() as c:
            known=[row["uid"] for row in c.execute("""SELECT DISTINCT l.uid FROM email_locations l JOIN emails e ON e.id=l.email_id
                WHERE l.account_id=%s AND l.folder=%s AND l.uidvalidity=%s AND l.internal_date<%s AND l.uid IS NOT NULL
                AND l.remote_deleted_at IS NULL AND e.purged_at IS NULL ORDER BY l.uid""",
                (acc["id"],folder["raw"],uv,limit)).fetchall()]
        if other:=old.difference(known):
            with db.conn() as c:
                unlinked+=len(other.difference(row["uid"] for row in c.execute("""SELECT uid FROM email_locations
                    WHERE account_id=%s AND folder=%s AND uidvalidity=%s AND uid IS NOT NULL""",(acc["id"],folder["raw"],uv)).fetchall()))
        if not known:
            continue
        # Two days of margin: SEARCH compares whole days in the server time zone.
        live=set(again(lambda: r.uid_search(None,"BEFORE",_imap_date((limit+timedelta(days=2)).date())),
                       (folder["raw"],uv,True),refusals=3))
        uids=[uid for uid in known if uid in live]
        gone+=len(known)-len(uids)
        pending.append((folder["raw"],uv,uids))
    candidates=sum(len(uids) for _,_,uids in pending)
    if gone:
        ctx.log(f"Pulizia IMAP: {gone} email archiviate non visibili sul server, ignorate")
    if unlinked:
        ctx.unlinked=unlinked
        ctx.log(f"Pulizia IMAP: {unlinked} email vecchie sul server non collegate all’archivio, ignorate. "
                "Per collegarle avvia una sincronizzazione con «Tutto»")
    if candidates>maximum:
        raise ValueError(f"{candidates} email più vecchie di {acc['retention_days']} giorni da togliere, soglia {maximum}. Nessuna tolta. "
                         "Per procedere alza «Massimo email da cancellare per volta» in Account IMAP")

    def report(force=False):
        ctx.messages=done
        ctx.update(total=candidates,progress=min(done,candidates),force=force,
                   message=f"Pulizia IMAP: {done}/{candidates} email controllate, {count} tolte dal server, {skipped} saltate")

    def command(*args):
        typ,data=r.M.uid(*args)
        if typ!="OK":
            raise ImapRefused(f"Errore IMAP {args[0]} {server_text(data)}".rstrip())

    def allowed(cur):
        """The account and its cleanup rules are still those of this job."""
        return cur.execute("""SELECT id FROM accounts WHERE id=%s AND retention_scope=%s AND enabled AND host=%s AND port=%s AND username=%s AND (%s OR sync_minutes>0)
                AND retention_days=%s AND retention_mode=%s FOR SHARE""",
                (acc["id"],acc["retention_scope"],acc["host"],acc["port"],acc["username"],not ctx.params.get("scheduled"),acc["retention_days"],acc["retention_mode"])).fetchone()

    def purge(name,uv,item,repeated=False):
        """Delete from the Gmail trash the copy of a message just moved there."""
        r.select(trash["raw"],readonly=False)
        mapped=r.uid_search(None,"X-GM-MSGID",str(item["gm_msgid"]))
        if mapped or not repeated:
            if len(mapped)!=1:
                raise RuntimeError("Copia nel cestino Gmail non identificabile")
            check=r.fetch(mapped,"(UID X-GM-MSGID BODY.PEEK[])")
            if (len(check)!=1 or check[0]["uid"]!=mapped[0] or check[0]["gm_msgid"]!=item["gm_msgid"]
                    or check[0]["body"]!=item["body"]):
                raise RuntimeError("Verifica cestino Gmail fallita")
            command("STORE",str(mapped[0]),"+FLAGS.SILENT",r"(\Deleted)")
            command("EXPUNGE",str(mapped[0]))
        if r.select(name,readonly=False)!=uv:
            raise RuntimeError("UIDVALIDITY cambiata")

    def remove(name,uv,row,item,digest):
        """Delete one verified message. True when removed, False when skipped, "stop" if the rules changed."""
        uid=row["uid"]
        got=[item]
        with db.conn() as c,c.cursor() as cur:
            if not allowed(cur):
                return "stop"
            cur.execute("SELECT id FROM emails WHERE id=%s AND raw_sha256=%s FOR UPDATE",(row["id"],digest))
            if not cur.fetchone() or not verify_email(cur,row["id"]):
                skip("copia in archivio non integra",row["id"])
                return False
            if r.is_gmail and not move:
                gm=got[0]["gm_msgid"]
                if not gm:
                    skip("identificativo Gmail mancante",row["id"])
                    return False
                command("MOVE",str(uid),imap_quote(trash["raw"]))
                purge(name,uv,got[0])
            elif move:
                command("MOVE",str(uid),imap_quote(trash["raw"]))
            else:
                command("STORE",str(uid),"+FLAGS.SILENT",r"(\Deleted)")
                command("EXPUNGE",str(uid))
        return True

    def record(name,uv,uids):
        with db.conn() as c:
            c.execute("""UPDATE email_locations SET remote_deleted_at=now() WHERE account_id=%s
                AND folder=%s AND uidvalidity=%s AND uid=ANY(%s)""",(acc["id"],name,uv,uids))
            c.commit()

    def secure(name,uv,row,item,digest):
        """Make sure the archive holds these exact bytes, then return the row to remove, or None."""
        place=(acc["id"],name,uv,row["uid"])
        with db.conn() as c:
            outcome=mark_exact(c,row["id"],digest,item["body"],place)
            mid=row["id"]
            if outcome is None:
                mid=archive_variant(c,mid,digest,item["body"],place,item["internal_date"])
            c.commit()
        if mid is None:
            return None
        if outcome:
            adopted.append(mid)
        elif outcome is None:
            variants.append(mid)
        return dict(row,id=mid,raw_sha256=digest)

    def compare(name,uv,rows):
        """Download the messages not yet compared with the archive and mark the identical ones.
        Returns those that can be removed together and those left to handle one at a time."""
        nonlocal done,skipped
        ready,rest=[],[]
        for part in range(0,len(rows),25):
            ctx.check_cancel()
            chunk=rows[part:part+25]
            found={}
            for item in again(lambda: r.fetch([row["uid"] for row in chunk],"(UID INTERNALDATE BODY.PEEK[])"),where):
                found.setdefault(item["uid"],[]).append(item)
                ctx.bytes+=len(item["body"] or b"")
            for row in chunk:
                got=found.get(row["uid"],[])
                if len(got)!=1 or not got[0]["body"] or not got[0]["internal_date"] or got[0]["internal_date"]>=limit:
                    rest.append(row)
                    continue
                digest=hashlib.sha256(got[0]["body"]).hexdigest()
                exact=secure(name,uv,row,got[0],digest)
                if not exact:
                    done+=1
                    skipped+=1
                    skip("contenuto diverso dalla copia in archivio",row["id"])
                    ctx.retained=(count,skipped)
                    report()
                    continue
                ready.append(exact)
        return ready,rest

    def together(name,uv,rows):
        """Remove at once the messages the sync already compared with the archive.
        Returns those left to handle one at a time, or "stop" if the rules changed."""
        nonlocal count,done
        if not rows or (r.is_gmail and not move):
            return rows
        found={}
        for item in again(lambda: r.fetch([row["uid"] for row in rows],"(UID INTERNALDATE)"),where):
            found.setdefault(item["uid"],[]).append(item["internal_date"])
        ready,rest=[],[]
        for row in rows:
            dates=found.get(row["uid"],[])
            (ready if len(dates)==1 and dates[0] and dates[0]<limit else rest).append(row)
        refused=0
        while ready:
            try:
                with db.conn() as c,c.cursor() as cur:
                    if not allowed(cur):
                        return "stop"
                    now={x["id"]:x["raw_sha256"] for x in cur.execute(
                        "SELECT id,raw_sha256 FROM emails WHERE id=ANY(%s) AND purged_at IS NULL ORDER BY id FOR UPDATE",
                        (sorted({row["id"] for row in ready}),)).fetchall()}
                    good={row["id"] for row in ready if now.get(row["id"])==row["raw_sha256"] and verify_email(cur,row["id"])}
                    rest+=[row for row in ready if row["id"] not in good]
                    ready=[row for row in ready if row["id"] in good]
                    if not ready:
                        break
                    uids=",".join(str(row["uid"]) for row in ready)
                    if move:
                        command("MOVE",uids,imap_quote(trash["raw"]))
                    else:
                        command("STORE",uids,"+FLAGS.SILENT",r"(\Deleted)")
                        command("EXPUNGE",uids)
                # An accepted command is not proof: some servers answer OK without moving anything.
                uids=",".join(str(row["uid"]) for row in ready)
                present=set(again(lambda: r.uid_search(None,"UID",uids),where))
                removed=[row for row in ready if row["uid"] not in present]
                ready=[row for row in ready if row["uid"] in present]
                refused=refused+1 if ready else 0
                again.failures=0
            except TEMPORARY as exc:
                again.reconnect(exc,where)
                # The server may have carried out all or part of the command before failing.
                uids=",".join(str(row["uid"]) for row in ready)
                present=set(again(lambda: r.uid_search(None,"UID",uids),where))
                removed=[row for row in ready if row["uid"] not in present]
                ready=[row for row in ready if row["uid"] in present]
                refused+=1
            if removed:
                record(name,uv,[row["uid"] for row in removed])
                count+=len(removed)
                done+=len(removed)
                ctx.retained=(count,skipped)
                report()
            if refused>=3:
                rest+=ready
                break
        return sorted(rest,key=lambda row:row["uid"])

    if candidates:
        # New phase: rates and remaining time must not include the sync.
        ctx.started=time.monotonic()
        ctx.bytes=0
        ctx.log(f"Pulizia IMAP: {candidates} email più vecchie di {acc['retention_days']} giorni da controllare")
        report(True)
    for name,uv,uids in pending:
        if not uids:
            continue
        where=(name,uv,False)
        if again(lambda: r.select(name, readonly=False),where)!=uv:
            raise RuntimeError("UIDVALIDITY cambiata")
        for start in range(0,len(uids),100):
            ctx.check_cancel()
            again.refresh(where)
            with db.conn() as c:
                rows = c.execute("""SELECT l.uid,e.id,e.raw_sha256,bool_or(l.verified_sha IS NOT DISTINCT FROM e.raw_sha256) AS verified FROM email_locations l
                    JOIN emails e ON e.id=l.email_id WHERE l.account_id=%s AND l.folder=%s
                    AND l.uidvalidity=%s AND l.uid=ANY(%s) AND l.internal_date<%s
                    AND l.remote_deleted_at IS NULL AND e.purged_at IS NULL GROUP BY 1,2,3 ORDER BY l.uid""",
                    (acc["id"],name,uv,uids[start:start+100],limit)).fetchall()
            if not rows:
                continue
            if count+len(rows)>maximum:
                raise ValueError(f"soglia {maximum} raggiunta, email già tolte: {count}. "
                                 "Per procedere alza «Massimo email da cancellare per volta» in Account IMAP")
            ready=[row for row in rows if row.get("verified")]
            left=[row for row in rows if not row.get("verified")]
            if move or not r.is_gmail:
                checked,left=compare(name,uv,left)
                ready+=checked
            rest=together(name,uv,ready)
            if rest=="stop":
                return count, skipped
            left+=rest
            for part in range(0,len(left),25):
                if part:
                    ctx.check_cancel()
                rows=left[part:part+25]
                fields="(UID INTERNALDATE BODY.PEEK[] X-GM-MSGID)" if r.is_gmail else "(UID INTERNALDATE BODY.PEEK[])"
                responses={}
                for item in again(lambda: r.fetch([row["uid"] for row in rows],fields),where):
                    responses.setdefault(item["uid"],[]).append(item)
                    ctx.bytes+=len(item["body"] or b"")
                for row in rows:
                    report()
                    done+=1
                    skipped+=1
                    uid = row["uid"]
                    got = responses.get(uid,[])
                    if len(got)!=1 or got[0]["uid"]!=uid or not got[0]["body"] or not got[0]["internal_date"]:
                        skip("il server non ha restituito il messaggio",row["id"])
                        continue
                    if got[0]["internal_date"] >= limit:
                        skip("più recenti secondo il server",row["id"])
                        continue
                    digest=hashlib.sha256(got[0]["body"]).hexdigest()
                    if digest!=row["raw_sha256"]:
                        # A Takeout copy is never enough: commit the exact original before deleting it.
                        exact=secure(name,uv,row,got[0],digest)
                        if not exact:
                            skip("contenuto diverso dalla copia in archivio",row["id"])
                            continue
                        row=exact
                    refused=0
                    while True:
                        try:
                            outcome=remove(name,uv,row,got[0],digest)
                            if outcome is True and again(lambda: r.uid_search(None,"UID",str(uid)),where):
                                refused+=1
                                if refused<3:
                                    continue
                                skip("il server rifiuta la rimozione",row["id"])
                                break
                        except TEMPORARY as exc:
                            again.reconnect(exc,where)
                            # The server may have carried out the command before failing.
                            if not again(lambda: r.uid_search(None,"UID",str(uid)),where):
                                outcome=True
                                if r.is_gmail and not move:
                                    with db.conn() as c:
                                        unchanged=allowed(c)
                                    if unchanged:
                                        again(lambda: purge(name,uv,got[0],True),where)
                                    else:
                                        ctx.note(f"Pulizia IMAP: regole cambiate, email {row['id']} lasciata nel cestino del server")
                            else:
                                refused+=1
                                if refused<3:
                                    continue
                                skip("il server rifiuta la rimozione",row["id"])
                                break
                        if outcome=="stop":
                            return count, skipped
                        if outcome:
                            record(name,uv,[uid])
                            again.failures=0
                            count+=1
                            skipped-=1
                            ctx.retained=(count,skipped)
                        break
    for name,uv,uids in pending if count else ():
        # Last check: whatever the server still has goes back among the messages to remove.
        if again(lambda: r.select(name,readonly=True),refusals=3)==uv:
            still=set(again(lambda: r.uid_search(None,"BEFORE",_imap_date((limit+timedelta(days=2)).date())),(name,uv,True),refusals=3))
            if back:=unmark(name,uv,still.intersection(uids)):
                count-=len(back)
                skipped+=len(back)
                ctx.retained=(count,skipped)
                ctx.log(f"Pulizia IMAP: {len(back)} email risultano ancora sul server, saranno riprese alla prossima pulizia")
    if candidates:
        report(True)
        ctx.update(progress=candidates,force=True)
    return count, skipped


def append_original(client,mailbox,flags,raw,stamp=None):
    """Use imaplib's literal framing directly. IMAP4.append rewrites CR and LF."""
    client.literal=raw
    try:
        return client._simple_command("APPEND",imap_quote(mailbox),"("+flags+")", *([imaplib.Time2Internaldate(stamp)] if stamp else []))
    finally:
        client.literal=None


def transport_normalized(raw):
    """Optional comparison for APPEND only; never authorizes deletion."""
    headers,sep,body=raw.replace(b"\r\n",b"\n").partition(b"\n\n")
    if not sep:
        return raw
    keep=[]
    skip=False
    for line in headers.split(b"\n"):
        if not line.startswith((b" ",b"\t")):
            skip=line.partition(b":")[0].lower() in (b"received",b"return-path",b"delivered-to",b"x-original-to")
        if not skip:
            keep.append(line)
    return b"\n".join(keep)+sep+body+(b"" if body.endswith(b"\n") else b"\n")


def restore_job(ctx):
    import json
    from .archive import resolve_target_ids
    from .store import load_raw,sha256
    from .util import imap_utf7_encode
    acc=load_account(int(ctx.params["account_id"]))
    identity=json.dumps([acc["host"],acc["port"],acc["username"]])
    r=Remote(acc).connect()
    try:
        folders=r.folders()
        delim=folders[0].get("delim","/") if folders else "/"
        existing={f["raw"] for f in folders}
        with db.conn() as c:
            if not c.execute("SELECT 1 FROM restore_plan WHERE job_id=%s",(ctx.id,)).fetchone():
                for mid in resolve_target_ids(ctx.params):
                    locations=c.execute("""SELECT e.raw_sha256,l.vfolder,l.source_type,l.folder,l.source_path,l.hidden
                        FROM emails e LEFT JOIN email_locations l ON l.email_id=e.id
                        WHERE e.id=%s AND e.purged_at IS NULL""",(mid,)).fetchall()
                    original=[l for l in locations if ctx.params.get("original") and l["source_type"]=="imap" and l["folder"]]
                    locations=original or [l for l in locations if not l.get("hidden")] or locations[:1]
                    if not locations:
                        raise ValueError("Missing message")
                    for loc in locations:
                        path=ctx.params.get("folder","")
                        if ctx.params.get("tree"):
                            source=loc["vfolder"]
                            if original:
                                saved=loc["source_path"] or ""
                                source=saved[10:] if saved.startswith("imap-path:") else imap_utf7_decode(loc["folder"])
                            path+=(delim if path else "")+(source or "INBOX").replace("/",delim)
                        if not path or any(ord(x)<32 for x in path):
                            raise ValueError("Invalid mailbox")
                        c.execute("""INSERT INTO restore_plan(job_id,mid,sha,destination,identity_key)
                             VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                             (ctx.id,mid,loc["raw_sha256"],imap_utf7_encode(path),identity))
            plan=c.execute("SELECT * FROM restore_plan WHERE job_id=%s ORDER BY destination,mid",(ctx.id,)).fetchall()
        ctx.update(total=len(plan),progress=0,message="IMAP APPEND",force=True)
        selected=None
        count=0
        for i,item in enumerate(plan,1):
            box,mid=item["destination"],item["mid"]
            if identity!=item["identity_key"]:
                raise ValueError("Destination changed")
            ctx.update(progress=i-1,message=f"IMAP APPEND {mid}")
            if item["done"]:
                continue
            with db.conn() as c,c.cursor() as cur:
                row=cur.execute("""SELECT seen,flagged,msgid_norm,coalesce((SELECT min(internal_date) FROM email_locations
                    WHERE email_id=e.id),date) AS stamp FROM emails e WHERE id=%s AND purged_at IS NULL""",(mid,)).fetchone()
                raw=load_raw(cur,mid)
            if not row or sha256(raw)!=item["sha"]:
                raise ValueError("SHA-256 mismatch")
            if box not in existing:
                if r.M.create(imap_quote(box))[0]!="OK":
                    raise ValueError("CREATE failed")
                existing.add(box)
            if box!=selected:
                r.select(box)
                selected=box
            query=f"LARGER {max(0,len(raw)-1)} SMALLER {len(raw)+1}"
            normalized=None
            msgid=row.get("msgid_norm") or ""
            if ctx.params.get("tolerant") and re.fullmatch(r"[!-~]{1,511}",msgid):
                query=f"OR ({query}) HEADER Message-ID {imap_quote(msgid)}"
                normalized=transport_normalized(raw)
            for uid in r.uid_search(None,query):
                hits=r.fetch([uid],"(UID BODY.PEEK[])")
                if len(hits)!=1 or not hits[0].get("body"):
                    raise ValueError("Cannot verify IMAP copy")
                if hits[0]["body"]==raw or (normalized and transport_normalized(hits[0]["body"])==normalized):
                    break
            else:
                flags=" ".join(x for x,key in [(r"\Seen","seen"),(r"\Flagged","flagged")] if row[key])
                status,_=append_original(r.M,box,flags,raw,row["stamp"])
                if status!="OK":
                    raise ValueError(f"APPEND failed at {mid}")
                count+=1
            with db.conn() as c:
                c.execute("UPDATE restore_plan SET done=1 WHERE job_id=%s AND mid=%s AND destination=%s",(ctx.id,mid,box))
        ctx.update(progress=len(plan),force=True)
        with db.conn() as c:
            c.execute("DELETE FROM restore_plan WHERE job_id=%s",(ctx.id,))
        return {"restored":count,"skipped":len(plan)-count},f"IMAP APPEND: {count} / {len(plan)}"
    finally:
        r.close()
