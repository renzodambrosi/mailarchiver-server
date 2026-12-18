"""Utility: UTF-7 modificato (nomi cartelle IMAP), cifratura segreti."""
import base64
import json

from cryptography.fernet import Fernet, InvalidToken

from .config import settings


def imap_utf7_decode(s: str | bytes) -> str:
    if isinstance(s, bytes):
        s = s.decode("ascii", "replace")
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "&":
            j = s.find("-", i)
            if j == -1:
                out.append(s[i:])
                break
            if j == i + 1:
                out.append("&")
            else:
                b64 = s[i + 1:j].replace(",", "/")
                b64 += "=" * (-len(b64) % 4)
                try:
                    out.append(base64.b64decode(b64).decode("utf-16-be"))
                except Exception:  # noqa: BLE001
                    out.append(s[i:j + 1])
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def imap_utf7_encode(s: str) -> str:
    out, buf = [], []

    def flush():
        if buf:
            b = base64.b64encode("".join(buf).encode("utf-16-be")).decode().rstrip("=").replace("/", ",")
            out.append("&" + b + "-")
            buf.clear()

    for c in s:
        if 0x20 <= ord(c) <= 0x7E:
            flush()
            out.append("&-" if c == "&" else c)
        else:
            buf.append(c)
    flush()
    return "".join(out)


def imap_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


_f = Fernet(settings.fernet_key)


def encrypt(obj) -> str | None:
    if obj is None:
        return None
    return _f.encrypt(json.dumps(obj).encode()).decode()


def decrypt(token: str | None):
    if not token:
        return None
    try:
        return json.loads(_f.decrypt(token.encode()))
    except (InvalidToken, ValueError):
        return None
