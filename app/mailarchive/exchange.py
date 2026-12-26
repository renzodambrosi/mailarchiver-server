"""Recognize Exchange conversion notices. Never discard an existing local copy."""
import imaplib
from email import policy
from email.parser import BytesHeaderParser
from . import db
from .store import load_raw


def microsoft(account):
    return account["provider"]=="office365" or account["host"].lower() in ("outlook.office365.com","outlook.office.com")


def placeholder(raw):
    if not raw or len(raw)>65536:
        return False
    hdr=BytesHeaderParser(policy=policy.default).parsebytes(raw)
    subject=str(hdr.get("Subject","")).casefold()
    sender=str(hdr.get("From","")).casefold()
    return ("retrieval using the imap4 protocol failed" in subject or
            ("imap4" in subject and "exchange" in sender and
             not subject.startswith(("re:","fw:","fwd:"))))


def recover(remote,item):
    if not placeholder(item["body"]):
        return True
    for fields in ("(UID BODY.PEEK[])","(UID RFC822)"):
        try:
            rows=remote.fetch([item["uid"]],fields)
        except (RuntimeError,imaplib.IMAP4.error,OSError):
            continue
        for row in rows:
            if row["uid"]==item["uid"] and row["body"] and not placeholder(row["body"]):
                item["body"]=row["body"]
                return True
    return False


def quarantine(account,ctx):
    # Detach only this account's UID. Retain the original notice for review.
    with db.conn() as c,c.cursor() as cur:
        rows=cur.execute("""SELECT DISTINCT e.id FROM emails e JOIN email_locations l ON l.email_id=e.id
            WHERE l.account_id=%s AND l.uid IS NOT NULL AND e.purged_at IS NULL AND e.raw_size<=65536
            AND e.subject ILIKE '%%imap4%%'""",(account,)).fetchall()
        for row in rows:
            ctx.check_cancel()
            if placeholder(load_raw(cur,row["id"])):
                cur.execute("""INSERT INTO email_locations(email_id,vfolder,source_type,source_path)
                    VALUES(%s,'Exchange/IMAP4','file','Exchange') ON CONFLICT DO NOTHING""",(row["id"],))
                cur.execute("DELETE FROM email_locations WHERE email_id=%s AND account_id=%s AND uid IS NOT NULL",
                            (row["id"],account))
                ctx.log(f"Exchange/IMAP4 · #{row['id']}")
