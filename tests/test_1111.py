import binascii, io, re, hashlib, json
from types import SimpleNamespace
import pytest
from mailarchive import formats,store,pending
from mailarchive.importers.cache import import_cached

@pytest.mark.parametrize("size",[1,2,3,7,17,4096])
def test_mbox_chunks(size):
    raw=b"From hello\n>From foo\n>>From a\nxFrom no\r\n\n"+b">"*101+b"From abc\nFro"
    out=io.BytesIO()
    formats.mbox(out,dict(from_addr="addr@test",date=None),(raw[i:i+size] for i in range(0,len(raw),size)))
    assert out.getvalue().split(b"\n",1)[1]==re.sub(rb"(?m)^(>*From )",rb">\1",raw)+b"\n\n"

@pytest.mark.parametrize("cte",["quoted-printable","x-uuencode","base64"])
def test_split_mime(cte,monkeypatch):
    data=b"abc=20def=\r\n=3D=0Aend" if cte=="quoted-printable" else (
        b"begin 644 a\n"+binascii.b2a_uu(b"message")+b"`\nend\n" if cte=="x-uuencode" else b"YWJjZA==")
    for i in range(1,len(data)):
        monkeypatch.setattr(store,"body_chunks",lambda *a:(data[:i],data[i:]))
        assert b"".join(store.attachment_blocks(None,1,"",2,cte))==store.ms.decode_body(data,cte)

def test_describe():
    kind,p=pending.describe(dict(type="import_path",status="paused",params={"path":"/secret","ticket":"hidden","vfolder":"Office"},
        resume_state=dict(stamp="100:server",offset=10,count=1,chain="digest")))
    assert p["resume"]["offset"]==10 and p["vfolder"]=="Office"
    assert "path" not in p and "ticket" not in p

def test_cache_seek(tmp_path,monkeypatch):
    from mailarchive.config import settings
    monkeypatch.setattr(settings,"work_dir",str(tmp_path))
    records=[]
    data=b""
    for msg in (b"one",b"two"):
        meta=[len(msg),"Folder","Source",None,None,hashlib.sha256(msg).hexdigest()]
        data+=json.dumps(meta).encode()+b"\n"+msg
        records.append(len(data))
    cache=tmp_path/"resume-7-stamp"
    cache.write_bytes(data)
    seen=[]
    ctx=SimpleNamespace(check_cancel=lambda:None,update=lambda **kw:None,id=7)
    imp=SimpleNamespace(position=SimpleNamespace(signature="stamp",offset=records[0]),ctx=ctx,ingest=lambda msg,*a:seen.append(msg))
    import_cached(imp,"","","never reopen source")
    assert seen==[b"two"] and not cache.exists()
