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


def test_office():
    import io,zipfile
    from mailarchive import office
    for name in ('xlsb','vsdx','ott','dotm','wps','numbers','pages','potx','fodt'):
        assert office.identify('abc.'+name,'',b'x')=='.'+name
        assert name in office.RULE
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as z:
        z.writestr('xl/workbook.bin','x')
    assert office.identify('file.doc','',data.getvalue())=='.xlsb'
    assert office.identify('file','application/msword',b'x')=='.doc'
