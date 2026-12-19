from unittest.mock import Mock,MagicMock
from mailarchive import reconcile,takeout
import pytest


def test_gaps(tmp_path):
    for i in [1,3]:
        (tmp_path/f"takeout-20261201T120000Z-{i:03}.zip").write_bytes(b"test")
    with pytest.raises(ValueError):
        takeout.volumes(tmp_path)
    (tmp_path/"takeout-20261201T120000Z-002.zip").write_bytes(b"x")
    takeout.volumes(tmp_path)


def test_matching(monkeypatch):
    from datetime import datetime,timezone
    import hashlib
    r=Mock(is_gmail=True)
    r.all_mail_folder.return_value={"raw":"ALL"}
    r.select.return_value=4
    r.uid_search.return_value=[1,2,3,4]
    def fetch(ids,fields):
        assert "PEEK" in fields
        headers="HEADER" in fields
        return [dict(uid=i,gm_msgid=i if headers or i!=2 else 55,
                    internal_date=datetime.now(timezone.utc),
                    body=b"Message-ID: <a@example.org>\r\n" if headers else b"wrong" if i==3 else b"right") for i in ids]
    r.fetch.side_effect=fetch
    c=MagicMock()
    monkeypatch.setattr(reconcile.db,'conn',lambda:c)
    conn=c.__enter__.return_value
    conn.execute.side_effect=[[dict(uid=4)],[dict(msgid_norm=reconcile.store.normalize_msgid("<a@example.org>"))]]
    def lookup(query,args):
        return Mock(fetchone=lambda:dict(id=10) if args[0]==hashlib.sha256(b'right').hexdigest() else None)
    conn.cursor.return_value.__enter__.return_value.execute.side_effect=lookup
    monkeypatch.setattr(reconcile.store,'verify_email',lambda *a:True)
    add=Mock()
    monkeypatch.setattr(reconcile.store,'add_locations',add)
    report,_=reconcile.run(Mock(),r,dict(id=1,provider='gmail',name='gmail'))
    assert report==dict(scanned=4,known=1,linked=1,candidates=3)
    assert add.call_args.args[2][0]["uid"]==1
    r.select.assert_called_once_with("ALL",readonly=True)
