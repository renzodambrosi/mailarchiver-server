import base64
import hashlib
import os
import sys
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ.setdefault("MS_CLIENT_ID", "00000000-test")
from mailarchive import oauth  # noqa: E402
from mailarchive.config import settings  # noqa: E402


class FakeResp:
    def __init__(self, status, data):
        self.status_code, self._d = status, data

    def json(self):
        return self._d


def test_browser_flow_pkce(monkeypatch):
    monkeypatch.setattr(settings, "ms_client_id", "00000000-test")
    d = oauth.start_browser_flow(7, "user@contoso.com")
    q = parse_qs(urlparse(d["auth_url"]).query)
    assert q["client_id"] == ["00000000-test"]
    assert q["code_challenge_method"] == ["S256"]
    assert q["redirect_uri"] == [settings.ms_redirect_uri]
    assert q["login_hint"] == ["user@contoso.com"]
    assert "IMAP.AccessAsUser.All" in q["scope"][0]
    assert "prompt" not in q
    challenge = q["code_challenge"][0]
    sent = {}

    def fake_post(url, data, timeout):
        sent.update(data)
        return FakeResp(200, {"access_token": "AT", "refresh_token": "RT", "expires_in": 3600})

    monkeypatch.setattr(oauth.httpx, "post", fake_post)
    redirect = f"http://localhost:8080/api/oauth/ms/callback?code=CODE123&state={d['state']}&session_state=x"
    state, code, err = oauth.parse_redirect_url(redirect)
    aid, tok = oauth.finish_browser_flow(state, code, err)
    assert aid == 7 and tok["access_token"] == "AT" and tok["expires_at"] > 0
    assert sent["grant_type"] == "authorization_code" and sent["code"] == "CODE123"
    expected = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest()).rstrip(b"=").decode()
    assert expected == challenge
    assert oauth.pending_status(d["state"])["status"] == "done"
    # lo stesso state non è riutilizzabile
    with pytest.raises(RuntimeError, match="già completata"):
        oauth.finish_browser_flow(d["state"], "OTHER", None)


def test_unknown_state_and_error(monkeypatch):
    with pytest.raises(RuntimeError):
        oauth.finish_browser_flow("non-esiste", "x")
    monkeypatch.setattr(settings, "ms_client_id", "00000000-test")
    d = oauth.start_browser_flow(1)
    with pytest.raises(RuntimeError, match="consent"):
        oauth.finish_browser_flow(d["state"], None, "AADSTS65001: user did not consent")
    assert oauth.pending_status(d["state"])["status"] == "error"
