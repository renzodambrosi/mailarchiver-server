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


def test_zip_progress_cancel(tmp_path):
    import zipfile
    from mailarchive.importers.files import _safe_extract
    from mailarchive.jobs import Cancelled
    archive=tmp_path/"test.zip"
    with zipfile.ZipFile(archive,"w") as z:
        z.writestr("../outside",b"bad")
        z.writestr("a/b",b"0"*3000000)
    ctx=Mock()
    ctx.update.side_effect=Cancelled
    with pytest.raises(Cancelled):
        _safe_extract(archive,tmp_path/"out",ctx)
    assert (tmp_path/"out/a/b").stat().st_size==1048576
    assert not (tmp_path/"outside").exists()
    assert ctx.zip_progress is None


def test_roots(monkeypatch,tmp_path):
    from mailarchive.config import Settings
    monkeypatch.setenv("TENANT_HOME",str(tmp_path))
    (tmp_path/"import2").mkdir()
    (tmp_path/"import9").mkdir()
    (tmp_path/"import3").symlink_to(tmp_path/"import2")
    assert [r["id"] for r in Settings().import_roots]==["1","2","9"]


def test_sync_snapshot():
    from mailarchive.jobs import enqueue_sync
    c=MagicMock()
    account=dict(id=5,host="imap.example.test",port=993,username="x",enabled=True,retention_scope="all",retention_days=40,retention_mode="trash")
    c.execute.return_value.fetchone.side_effect=[account,None,dict(id=11)]
    params={"account_id":5}
    assert enqueue_sync(c,params)==11
    account["retention_days"]=3
    assert params["retention"]["retention_days"]==40
    assert any("last_check_at" in call.args[0] for call in c.execute.call_args_list)
