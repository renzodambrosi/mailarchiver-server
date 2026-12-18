import os
import time
from http.cookies import SimpleCookie
from urllib.parse import parse_qs,urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

os.environ.setdefault("SERVER_SECRET",os.urandom(32).hex())
from mailarchive import gateway as g
from mailarchive.imap_client import calendar_folder

def test_calendar():
    account=dict(provider="office365",host="localhost")
    for name in ("Calendario","Calendario/NTSR - ferie","Calendar","Calendrier","Kalender","Calendário","予定表"):
        assert calendar_folder(account,dict(name=name,delim="/",flags=set()))
    for name in ("INBOX/Calendar","Calendario 2025","Calendari"):
        assert not calendar_folder(account,dict(name=name,delim="/",flags=set()))
    assert not calendar_folder(dict(account,provider="generic"),dict(name="Calendar",delim="/",flags=set()))

def test_identity(monkeypatch):
    issuer="https://identity.example.test/realms/family"
    monkeypatch.setattr(g,"ISSUER",issuer)
    monkeypatch.setattr(g,"CLIENT","archive")
    redirect=g.oidc_start("mobile")
    query=parse_qs(urlsplit(redirect.headers["location"]).query)
    cookie=SimpleCookie(redirect.headers["set-cookie"])["__Host-oidc"].value
    state=query["state"][0]
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    pub=jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(),as_dict=True)
    pub.update(kid="local")
    claims=dict(iss=issuer,aud="archive",sub="demo",iat=int(time.time()),exp=int(time.time())+60,nonce=query["nonce"][0])
    def reply(**data):
        return httpx.Response(200,json=data,request=httpx.Request("GET",issuer))
    def token(url,data,**kwargs):
        assert data["code"]=="fake"
        challenge=g.base64.urlsafe_b64encode(g.hashlib.sha256(data["code_verifier"].encode()).digest()).decode().rstrip("=")
        assert challenge==query["code_challenge"][0]
        return reply(id_token=jwt.encode(claims,key,algorithm="RS256",headers={"kid":"local"}))
    monkeypatch.setattr(httpx,"post",token)
    monkeypatch.setattr(httpx,"get",lambda *a,**kw:reply(keys=[pub]))
    assert g.keycloak_identity("fake",state,cookie)==("demo","mobile")
    with pytest.raises(ValueError):
        g.keycloak_identity("fake","bad",cookie)
    for field in ("iss","aud","nonce","azp"):
        with monkeypatch.context() as mp:
            mp.setitem(claims,field,"wrong")
            with pytest.raises((ValueError,jwt.InvalidTokenError)):
                g.keycloak_identity("fake",state,cookie)

def test_boolean():
    from mailarchive.expression import expression
    assert expression("a & (b | c)",str)=="((a AND ((b) OR (c))))"
    assert expression('"A & B"',str)=='(("A & B"))'
    for broken in ("a |","(a","& a","a (b)"):
        with pytest.raises(ValueError):
            expression(broken,str)


def test_cleanup_refuses_uid_change_and_unrelated_expunge():
    from types import SimpleNamespace
    from mailarchive.imap_client import _do_delete
    from unittest.mock import Mock
    remote=SimpleNamespace(select=lambda *a,**kw:17,caps=set(),M=Mock(),is_gmail=False)
    for uv in (0,15,17):
        with pytest.raises(RuntimeError):
            _do_delete(remote,{"raw":"INBOX"},None,[(5,1,None)],"permanent",Mock(),uv)
    remote.M.uid.assert_not_called()
    remote.M.expunge.assert_not_called()
