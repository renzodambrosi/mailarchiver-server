import gzip, io, json, hashlib, tarfile
from unittest.mock import Mock,MagicMock
import pytest
from mailarchive import protection as p


def archive(raw, digest):
    f=io.BytesIO()
    with tarfile.open(fileobj=f,mode="w") as tar:
        for name,value in [("emails/1.json",json.dumps(dict(sha256=digest)).encode()),
                           ("emails/1.eml",raw),("summary.json",b'{"emails":1,"hash_mismatch":0}')]:
            h=tarfile.TarInfo(name)
            h.size=len(value)
            tar.addfile(h,io.BytesIO(value))
    return f.getvalue()


def test_verify(tmp_path):
    path=tmp_path/"test.tgz"
    raw=b"Test"
    data=archive(raw,hashlib.sha256(raw).hexdigest())
    zipped=gzip.compress(data)
    for payload in (zipped,data):
        path.write_bytes(payload)
        p.verify(path,Mock(),1)
    for payload in (zipped[:-3],zipped[:-8]+bytes(8),data[:3072],archive(raw,"bad")):
        path.write_bytes(payload)
        with pytest.raises((OSError,ValueError,EOFError,tarfile.TarError)):
            p.verify(path,Mock(),1)


def test_settings():
    for value in (0,-1,None,False,1.2):
        with pytest.raises(ValueError):
            p.save(Mock(),dict(p.DEFAULT,keep=value))


def test_guard(monkeypatch):
    from mailarchive import imap_client as im
    db=MagicMock()
    monkeypatch.setattr(im.db,"conn",lambda:db)
    db.__enter__.return_value.execute.return_value.fetchone.side_effect=[None,dict(n=101)]
    remote=Mock(is_gmail=False,caps={"MOVE"})
    with pytest.raises(ValueError,match="^101 email più vecchie di 10 giorni da togliere, soglia 100[.] Nessuna tolta"):
        im.retain(Mock(),remote,dict(id=1,retention_mode="trash",retention_days=10),
                  [dict(raw="Inbox")],dict(raw="Trash"))
    remote.select.assert_not_called()


def test_limit_messages_in_english():
    from mailarchive import diagnostics as d
    token=d._en.set(True)
    try:
        for key in (k for k in d._catalog if "soglia {}" in k):
            text=d.tr(key.replace("{}","101"))
            assert "101" in text and "in IMAP accounts" in text and "soglia" not in text
    finally:
        d._en.reset(token)


def test_deletion_progress_in_english():
    from mailarchive import diagnostics as d
    token=d._en.set(True)
    try:
        assert d.tr("Pulizia IMAP: 25/3200 email controllate, 24 tolte dal server")=="IMAP cleanup: 25/3200 messages checked, 24 removed from server"
        assert d.tr("Pulizia IMAP: 3200 email più vecchie di 365 giorni da controllare")=="IMAP cleanup: 3200 messages older than 365 days to check"
        assert d.tr("Cartella 1/2: 5/9 email confrontate con l’archivio")=="Folder 1/2: 5/9 messages compared with the archive"
        assert d.tr("Cartella 1/2: 100/900 email tolte dal server")=="Folder 1/2: 100/900 messages removed from server"
        assert d.tr("Cartella 1/1: 5/9 email eliminate dal cestino")=="Folder 1/1: 5/9 messages deleted from Trash"
        assert d.tr("Cartella 1/2: ricerca delle email sul server")=="Folder 1/2: finding messages on the server"
    finally:
        d._en.reset(token)
