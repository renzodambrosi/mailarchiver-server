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


def test_takeout_checkpoint():
    from mailarchive import takeout
    headers=b"X-Gmail-Labels: Inbox\r\nX-Received: by 2002:db8::1;\r\n Wed, 10 Dec 2025 12:00:00 +0000\r\n\r\n"
    stamp=takeout.start("2025-12-10T12:00:00Z")
    assert takeout.received(headers)==stamp
    assert takeout.received(b"Subject: example\n\n"+headers)==0
    assert not takeout.received(headers.replace(b"2025",b"2099"))
    assert not takeout.received(headers.replace(b"X-Gmail",b"Other"))
    for v in ("2099-01-01T00:00:00Z","2025-01-01","bad"):
        with pytest.raises(ValueError):
            takeout.start(v)
    imp=Mock(deleted=0,latest=stamp,errors=0,orphans=0,new=0,dup=2)
    c=Mock()
    params=dict(gmail_identity=dict(host="h",username="u"),gmail_account_id=3)
    assert takeout.finish(c,imp,params).startswith("2025-12-08")
    params["takeout_start"]=stamp
    assert takeout.finish(c,imp,params).startswith("2025-12-10")
    imp.errors=1
    assert not takeout.finish(c,imp,params)
    assert c.execute.call_count==2


def test_takeout_sync_window():
    from datetime import datetime,timezone,timedelta
    cursor=datetime(2025,12,8,12,tzinfo=timezone.utc)
    a=dict(takeout_at=cursor,sync_days=0)
    for params in ({},{"scheduled":True}):
        window=im.sync_window(a,params,cursor,"UTC")
        assert window==(cursor-timedelta(hours=1),None)
        assert im._range_criteria(*window)[0]=="SINCE"
    for params in ({"full":True},{"scheduled":True}):
        assert im._range_criteria(*im.sync_window(dict(a,sync_days=-1),params,cursor,"UTC"))==["ALL"]
    assert im.sync_window({}, {},cursor,"UTC")== (None,None)


def test_takeout_cancel_before_checkpoint(monkeypatch,tmp_path):
    from mailarchive.importers import files
    imp=Mock(gmail_id=7,position=None)
    ctx=Mock(params=dict(path=str(tmp_path),gmail_account_id=7))
    ctx.check_cancel.side_effect=RuntimeError("cancel")
    monkeypatch.setattr(files,"Importer",Mock(return_value=imp))
    monkeypatch.setattr(files,"import_path",Mock())
    finish=Mock()
    monkeypatch.setattr(files.takeout,"finish",finish)
    with pytest.raises(RuntimeError,match="cancel"):
        files.run_import_job(ctx)
    finish.assert_not_called()


def test_sync_inclusive_seconds():
    from mailarchive.imap_client import sync_window
    def window(end):
        return sync_window({}, {"date_from":"2026-03-29","date_to":end}, None, "Europe/Rome")
    start,end=window("2026-03-29")
    assert start.strftime("%H:%M:%S%z")=="00:00:00+0100"
    assert end.strftime("%H:%M:%S%z")=="23:59:59+0200"
    assert window("2026-03-29T15:22")[1].second==59
    assert window("2026-03-29T15:22:00.000Z")[1].second==0
    assert window("2026-03-29T21:59:59.000Z")[1].isoformat()=="2026-03-29T21:59:59+00:00"
    assert window(None)[1] is None
