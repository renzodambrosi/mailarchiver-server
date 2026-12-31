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


@pytest.mark.parametrize("changed", ["source","trash",None])
def test_gmail_retention(monkeypatch,changed):
    from unittest.mock import MagicMock
    from datetime import datetime,timezone
    import hashlib
    from mailarchive import imap_client as im
    db=MagicMock()
    monkeypatch.setattr(im.db,"conn",lambda:db)
    monkeypatch.setattr(im,"verify_email",lambda *a:True)
    db.__enter__.return_value.execute.return_value.fetchone.side_effect=[None]
    db.__enter__.return_value.execute.return_value.fetchall.side_effect=[
        [],[dict(uid=12)],[dict(uid=12,id=3,raw_sha256=hashlib.sha256(b"mail").hexdigest())],[]]
    remote=MagicMock(is_gmail=True,caps={"MOVE","UIDPLUS"})
    remote.select.return_value=7
    remote.uid_search.side_effect=lambda _,key,*a:{"BEFORE":[12],"X-GM-MSGID":[41]}.get(key,[])
    remote.M.uid.return_value=("OK",[])
    remote.fetch.side_effect=[[dict(uid=uid,body=b"x" if changed==name else b"mail",
        gm_msgid=123,internal_date=datetime(2001,1,1,tzinfo=timezone.utc))]
        for uid,name in [(12,"source"),(41,"trash")]]
    account=dict(id=1,host="imap.example.test",port=993,username="demo",retention_scope="all",retention_days=30,retention_mode="permanent")
    def run():
        return im.retain(MagicMock(params={}),remote,account,[dict(raw="INBOX")],dict(raw="Trash"))
    if changed=="trash":
        with pytest.raises(RuntimeError,match="Verifica cestino"):
            run()
    else:
        assert run()==(int(changed is None),int(changed=="source"))
    calls=[c.args[:2] for c in remote.M.uid.call_args_list]
    assert calls==([] if changed=="source" else [("MOVE","12")] if changed else
                   [("MOVE","12"),("STORE","41"),("EXPUNGE","41")])


def test_public_address():
    from mailarchive.public_url import split_public
    assert split_public("https://Mail.Example.org:443/")==("https://mail.example.org","")
    assert split_public("https://localhost:8443/team/mail/")==("https://localhost:8443","/team/mail")
    for invalid in ("//host/mail", "https://u@host/mail", "https://host/../mail",
                    "https://host/f//a", "https://host/foo?x", "https://host/a#b",
                    "https://host/%2f", "https://host/unsafe'", "https://host/a;b"):
        with pytest.raises(ValueError):
            split_public(invalid)


@pytest.mark.parametrize("prefix",["","/mailarchiver","/team/Mobile"])
def test_templates_prefix(monkeypatch,prefix):
    from mailarchive import localization as loc
    monkeypatch.setattr(loc,"PREFIX",prefix)
    loc.render.cache_clear()
    try:
        for en in (True,False):
            for name in ("index.html","admin.html","mobile.html","login.html","starting.html"):
                html=loc.render(name,en)
                assert "__APP__" not in html and f'href="{prefix}/' in html
            for name in ("admin.js","mobile.js","app.js","client.js","login.js","preferences.js"):
                script=loc.render(name,en)
                assert "__APP__" not in script and prefix+"/" in script
    finally:
        loc.render.cache_clear()


def test_autoconfig_xml(monkeypatch):
    from mailarchive import discovery, connections
    from lxml import etree
    urls=[]
    def config(host,path):
        urls.append((host,path))
        if host=="autoconfig.thunderbird.net":
            return etree.fromstring(b"""<clientConfig><emailProvider><incomingServer type="imap">
                <hostname>imap.%EMAILDOMAIN%</hostname><port>143</port><socketType>STARTTLS</socketType>
                <authentication>SCRAM-SHA-256</authentication><username>%EMAILLOCALPART%</username></incomingServer></emailProvider></clientConfig>""")
    monkeypatch.setattr(discovery,"read_config",config)
    choice=connections.discover({"domain":"example.test"})[0]
    assert len(urls)==3 and choice["host"]=="imap.example.test"
    assert choice["auth"]==["scram"]
    assert choice["security"]=="starttls" and choice["localpart"]


def test_private_discovery_blocked():
    from mailarchive.discovery import connect
    with pytest.raises((ValueError,OSError)):
        connect("127.0.0.1",993)


def test_scheduled_empty_jobs():
    from mailarchive.worker import quiet_sync
    job=dict(type="imap_sync",params=dict(scheduled=True),batch=False)
    result=dict(new=0,errors=0)
    assert quiet_sync(job,result)
    for k in ("new","errors","cleaned","cleanup_skipped"):
        assert not quiet_sync(job,dict(result,**{k:1}))
    assert not quiet_sync(dict(job,params={}),result)
    assert not quiet_sync(dict(job,batch=True),result)


def test_discovery_methods():
    from mailarchive.discovery import capabilities
    from unittest.mock import Mock
    from io import BytesIO
    sock=Mock()
    assert capabilities(sock,BytesIO(b"* CAPABILITY AUTH=SCRAM-SHA-256 AUTH=EXTERNAL LOGINDISABLED\r\nA2 OK\r\n"))==["scram","external"]
    sock.sendall.assert_called_once_with(b"A2 CAPABILITY\r\n")


def test_pre_boolean_rules():
    from mailarchive.search import build_where
    rule={"q":"a & b","adv":[{"field":"text","value":"c | d"}]}
    _,args=build_where(dict(rule,legacy_search=True),None)
    assert {"a & b","c | d"}<=set(args.values())
    _,args=build_where(rule,None)
    assert {"a","b","c","d"}<=set(args.values())


def test_imap_patience(monkeypatch):
    from unittest.mock import Mock
    from mailarchive import imap_client as im
    from mailarchive.jobs import Cancelled
    monkeypatch.setattr(im,"RETRY_DELAYS",(0,)*4)
    remote,ctx=Mock(),Mock(started=0)
    again=im.Patience(ctx,remote,"Sincronizzazione",lambda: "")
    where=("INBOX",7,True)
    assert again(Mock(side_effect=[im.imaplib.IMAP4.abort("EOF"),im.ImapRefused("NO"),5]),where)==5
    assert remote.selected==where and remote.resume.call_count==2
    again.failures=0
    with pytest.raises(im.ImapRefused):
        again(Mock(side_effect=im.ImapRefused("NO")),refusals=3)
    again.failures=0
    remote.resume.side_effect=OSError("down")
    with pytest.raises(RuntimeError,match="down"):
        again(Mock(side_effect=OSError("down")))
    again.failures=0
    remote.resume.side_effect=Cancelled()
    with pytest.raises(Cancelled):
        again(Mock(side_effect=OSError("down")))
    with pytest.raises(ValueError):
        again(Mock(side_effect=ValueError("bug")))
