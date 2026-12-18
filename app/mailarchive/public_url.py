"""Public browser URLs. The reverse proxy strips the configured path on ingress."""
import hashlib
import os
import re
from urllib.parse import urlsplit


def split_public(value):
    parsed = urlsplit(value)
    prefix = parsed.path.removesuffix("/")
    if (parsed.scheme not in ("https", "http") or not parsed.hostname
            or parsed.username is not None or parsed.port == 0
            or any(c.isspace() or c in "\\?#" for c in value)
            or not re.fullmatch(r"(?:/[A-Za-z0-9_~-][A-Za-z0-9._~-]*)*", prefix)):
        raise ValueError("Invalid PUBLIC_URL")
    host = parsed.hostname.encode("idna").decode("ascii")
    if ":" in host:
        host = f"[{host}]"
    if parsed.port and parsed.port != (443 if parsed.scheme == "https" else 80):
        host += f":{parsed.port}"
    return f"{parsed.scheme}://{host}", prefix


ORIGIN, PREFIX = split_public(os.getenv("PUBLIC_URL", "http://localhost:8080"))
PUBLIC = ORIGIN + PREFIX
COOKIE_PATH = PREFIX + "/"
SUFFIX = "-" + hashlib.sha256(PREFIX.encode()).hexdigest()[:16] if PREFIX else ""
LANG_COOKIE = "archive_lang" + SUFFIX
