from unittest.mock import Mock,MagicMock
import pytest
from mailarchive import exchange,imap_client as im


def test_recover():
    remote=Mock()
    notice=b"From: Microsoft Exchange <postmaster@example.org>\r\nSubject: IMAP4 non disponibile\r\n\r\n"
    item=dict(uid=42,body=notice)
    remote.fetch.side_effect=[[item],[dict(uid=42,body=b"Subject: original\r\n\r\n")]]
    assert exchange.recover(remote,item) and remote.fetch.call_count==2
    assert b"original" in item["body"]
    assert not exchange.placeholder(b"Subject: report IMAP4\r\n\r\n")


def test_resume(monkeypatch):
    acc=dict(id=1,host="imap.example.test",port=993,username="x",provider="generic",auth_type="password",use_ssl=True,plain_imap=False,tls_verify=True)
    remote=im.Remote(acc)
    monkeypatch.setattr(im,"load_account",lambda aid:acc)
    remote.selected=("Inbox",7,True)
    remote.connect=Mock()
    remote.select=Mock(return_value=8)
    with pytest.raises(RuntimeError,match="UIDVALIDITY"):
        remote.resume()
    remote.connect.assert_called_once()


def test_no_drafts():
    remote=Mock(is_gmail=False,caps={"MOVE"})
    assert im.retain(Mock(),remote,dict(retention_mode="trash",retention_days=10),
        [dict(raw="Bozze",flags=["\\Drafts"]),dict(raw="Old",flags=["\\Trash"])],dict(raw="Trash"))==(0,0)
    remote.select.assert_not_called()
