"""OAuth2 Microsoft 365 per IMAP XOAUTH2.

Due flussi, entrambi con un'app "client pubblico" (nessun segreto):
  - authorization code + PKCE con redirect sul browser (come Thunderbird)
  - device code (codice da inserire su microsoft.com/devicelogin)
"""
import base64
import hashlib
import secrets
import threading
import time
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from .config import settings

SCOPE = "https://outlook.office.com/IMAP.AccessAsUser.All offline_access"


def _base():
    return f"https://login.microsoftonline.com/{settings.ms_tenant}/oauth2/v2.0"


def _token_data(r: httpx.Response) -> dict:
    data = r.json()
    if r.status_code != 200:
        raise RuntimeError(data.get("error_description") or data.get("error") or "errore OAuth")
    data["expires_at"] = time.time() + int(data.get("expires_in", 3600)) - 60
    return data


# ----------------------------------------------------------------------
# Authorization code + PKCE (redirect sul browser)

_pending: dict[str, dict] = {}  # state -> {account_id, verifier, created, status, error}
_lock = threading.Lock()
PENDING_TTL = 900


def start_browser_flow(account_id: int, login_hint: str | None = None) -> dict:
    if not settings.ms_client_id:
        raise RuntimeError("MS_CLIENT_ID non impostato nel file .env")
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)
    now = time.time()
    with _lock:
        for k in [k for k, v in _pending.items() if now - v["created"] > PENDING_TTL]:
            _pending.pop(k, None)
        _pending[state] = {"account_id": account_id, "verifier": verifier, "created": now,
                           "status": "pending", "error": None}
    q = {
        "client_id": settings.ms_client_id, "response_type": "code", "redirect_uri": settings.ms_redirect_uri,
        "response_mode": "query", "scope": SCOPE, "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    # Nessun "prompt": come Thunderbird. prompt=select_account può far ripresentare all'infinito
    # la scelta dell'account (rimbalzo tra tenant "common" e login aziendale/live.com).
    if login_hint:
        q["login_hint"] = login_hint
    return {"auth_url": f"{_base()}/authorize?{urlencode(q)}", "state": state,
            "redirect_uri": settings.ms_redirect_uri}


def pending_status(state: str) -> dict:
    with _lock:
        p = _pending.get(state)
        return {"status": p["status"], "error": p["error"]} if p else {"status": "unknown", "error": None}


def finish_browser_flow(state: str, code: str | None, error: str | None = None) -> tuple[int, dict]:
    """Scambia il codice con i token. Ritorna (account_id, tokens)."""
    with _lock:
        p = _pending.get(state)
    if not p or time.time() - p["created"] > PENDING_TTL:
        raise RuntimeError("richiesta di autorizzazione sconosciuta o scaduta: riprova dalla pagina Account")
    if p["status"] == "done":
        raise RuntimeError("autorizzazione già completata")
    try:
        if error:
            raise RuntimeError(error)
        if not code:
            raise RuntimeError("codice di autorizzazione mancante")
        r = httpx.post(f"{_base()}/token", data={
            "grant_type": "authorization_code", "client_id": settings.ms_client_id, "code": code,
            "redirect_uri": settings.ms_redirect_uri, "code_verifier": p["verifier"], "scope": SCOPE,
        }, timeout=30)
        tokens = _token_data(r)
    except Exception as e:
        with _lock:
            p.update(status="error", error=str(e))
        raise
    with _lock:
        p.update(status="done", verifier="")
    return p["account_id"], tokens


def parse_redirect_url(url: str) -> tuple[str | None, str | None, str | None]:
    """Da un URL di redirect incollato dall'utente estrae (state, code, errore)."""
    qs = parse_qs(urlparse(url.strip()).query)
    first = lambda k: (qs.get(k) or [None])[0]  # noqa: E731
    err = first("error_description") or first("error")
    return first("state"), first("code"), err


# ----------------------------------------------------------------------
# Device code

def start_device_flow() -> dict:
    if not settings.ms_client_id:
        raise RuntimeError("MS_CLIENT_ID non impostato nel file .env")
    r = httpx.post(f"{_base()}/devicecode", data={"client_id": settings.ms_client_id, "scope": SCOPE}, timeout=30)
    data = r.json()
    if r.status_code != 200:
        raise RuntimeError(data.get("error_description") or data.get("error") or f"HTTP {r.status_code}")
    return data  # user_code, verification_uri, device_code, interval, expires_in, message


def poll_device_flow(device_code: str) -> dict | None:
    """Ritorna i token se l'utente ha completato l'accesso, None se ancora in attesa."""
    r = httpx.post(
        f"{_base()}/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": settings.ms_client_id,
            "device_code": device_code,
        },
        timeout=30,
    )
    data = r.json()
    if r.status_code == 200:
        data["expires_at"] = time.time() + int(data.get("expires_in", 3600)) - 60
        return data
    if data.get("error") in ("authorization_pending", "slow_down"):
        return None
    raise RuntimeError(data.get("error_description") or data.get("error") or "errore OAuth")


def refresh(tokens: dict) -> dict:
    r = httpx.post(
        f"{_base()}/token",
        data={
            "grant_type": "refresh_token",
            "client_id": settings.ms_client_id,
            "refresh_token": tokens["refresh_token"],
            "scope": SCOPE,
        },
        timeout=30,
    )
    try:
        data = _token_data(r)
    except RuntimeError as e:
        raise RuntimeError(f"rinnovo token fallito ({e}): ripeti l'autorizzazione Microsoft") from e
    data.setdefault("refresh_token", tokens["refresh_token"])
    return data
