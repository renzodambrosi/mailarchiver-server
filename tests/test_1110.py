import hashlib,io,os
from types import SimpleNamespace
import pytest
from mailarchive.recovery import Position
from mailarchive.export import archive_message
from mailarchive.config import settings

def test_light_resume(tmp_path):
    p=tmp_path/"a.mbox"
    raw=b"Subject: one\n\nbody\n"
    sep=b"From a Fri Jan 01 00:00:00 2021\n"
    one=sep+raw+b"\n"
    p.write_bytes(one+sep+b"Subject: two\n\nbody\n")
    point=dict(offset=len(one),stamp=f"{p.stat().st_size}:0",count=1,
               chain=hashlib.sha256(hashlib.sha256(raw).hexdigest().encode()).hexdigest())
    ctx=SimpleNamespace(params=dict(path=str(p),light_resume=point),id=1,job={},check_cancel=lambda:None,log=lambda x:None)
    assert Position(SimpleNamespace(ctx=ctx)).offset==len(one)
    p.write_bytes(p.read_bytes().replace(b"one",b"bad"))
    with pytest.raises(ValueError):
        Position(SimpleNamespace(ctx=ctx))

def test_large_restore(tmp_path,monkeypatch):
    monkeypatch.setattr(settings,"work_dir",str(tmp_path))
    class Stream(io.BytesIO):
        def read(self,n=-1):
            assert 0<n<=1024**2
            return super().read(n)
    data=os.urandom(9*1024**2)
    with archive_message(Stream(data),len(data),lambda:None) as raw:
        assert hashlib.sha256(raw).digest()==hashlib.sha256(data).digest()
