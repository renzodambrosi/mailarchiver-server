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


def test_history():
    from mailarchive import light
    import sqlite3
    with sqlite3.connect(":memory:") as s:
        s.row_factory=sqlite3.Row
        s.executescript("""CREATE TABLE jobs(id INTEGER PRIMARY KEY,type,status,progress,total,message,log,created_at,started_at,finished_at);
            CREATE TABLE imap_folders(name);
            INSERT INTO imap_folders VALUES('INBOX');
            INSERT INTO jobs VALUES(1,'import_path','done',1,1,'OK',NULL,100,100,100),(2,'imap_sync','running',1,2,'X','',100,100,NULL);""")
        c=Mock()
        light.history(s,c,Mock())
        assert c.execute.call_count==2
        assert c.execute.call_args_list[0].args[1][1]=="done"


def test_segment_across_blocks(monkeypatch):
    from mailarchive import light
    import base64,sqlite3,hashlib,zlib,json
    blob=b'a'*(3*1024*1024+11)
    enc=base64.b64encode(blob)
    raw=b'header'+b'\r\n'.join(enc[i:i+76] for i in range(0,len(enc),76))+b'\r\nend'
    src=sqlite3.connect(':memory:')
    src.execute('CREATE TABLE blobs(sha256,data)')
    src.execute("INSERT INTO blobs VALUES('hash',?)",(blob,))
    msg=dict(skel=zlib.compress(b'headerend'),raw_size=len(raw),raw_sha256=hashlib.sha256(raw).hexdigest(),
             segs=json.dumps([dict(h='hash',o=6,l=76,e='\r\n',s='\r\n')]))
    assert light.rebuild(src,msg)==raw
    monkeypatch.setattr(light,'MAX',100)
    with pytest.raises(ValueError):
        light.rebuild(src,msg)
