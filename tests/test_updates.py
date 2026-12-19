from unittest.mock import Mock
from mailarchive.importers import files
import pytest


def test_partial(tmp_path):
    d=tmp_path/"Inbox"/"new"
    d.mkdir(parents=True)
    f=d/"msg:2,SF"
    f.write_bytes(b"From: a@example.test\nSubject: Subject\n\nbody")
    for p in (f,d,d.parent):
        imp=Mock(ctx=None)
        imp.bytes_done=0
        files.import_path(imp,str(p),"Import/Inbox")
        imp.mailbox.assert_called_once_with(f.read_bytes(),"Import/Inbox",str(f),f.name)
    m=tmp_path/"Bad.msf"
    m.touch()
    m.with_suffix("").touch()
    with pytest.raises(ValueError):
        files.import_path(imp,str(m),"bad")
