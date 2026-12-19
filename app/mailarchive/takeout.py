"""A Takeout is a snapshot, not an IMAP UID sequence."""
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


def start(value):
    if not value:
        return 0
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not dt.tzinfo or not 1 <= dt.timestamp() <= time.time():
        raise ValueError
    return int(dt.timestamp())


def received(raw):
    head = re.split(rb"\r?\n\r?\n", raw[:65536], 1)[0]
    head = re.sub(rb"\r?\n[ \t]+", b" ", head).lower()
    if not re.search(rb"(?m)^x-gmail-labels:", head):
        return 0
    for line in head.splitlines():
        if line.startswith(b"x-received: by ") or (line.startswith(b"received:") and b"by mx.google.com " in line):
            try:
                dt = parsedate_to_datetime(line.rsplit(b";", 1)[1].decode("ascii"))
                if dt.tzinfo and 0 < dt.timestamp() <= time.time():
                    return int(dt.timestamp())
            except (IndexError, ValueError, OverflowError, TypeError):
                continue
    return 0


def finish(c, imp, params):
    stamp = params.get("takeout_start") or imp.latest - 172800
    if stamp <= 0 or imp.errors or imp.orphans or not (imp.new or imp.dup):
        return None
    dt = datetime.fromtimestamp(stamp, timezone.utc)
    a = params["gmail_identity"]
    if c.execute("""UPDATE accounts SET sync_cursor=%s,takeout_at=%s
                     WHERE id=%s AND provider='gmail' AND host=%s AND username=%s""",
                 (dt, dt, params["gmail_account_id"], a["host"], a["username"])).rowcount:
        return dt.isoformat()
