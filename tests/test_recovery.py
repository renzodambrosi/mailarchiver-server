from mailarchive import vault,recovery
from mailarchive.importers.files import iter_mbox
from unittest.mock import Mock
import pytest


def test_portable():
    a=dict(id=1,username="a",host="imap.test",port=993,use_ssl=True,plain_imap=False,auth_type="password",tls_verify=True,starttls=False)
    data=vault.pack([a],"portable-test")
    assert vault.match(a,vault.unpack(data,"portable-test"))["id"]==1
    with pytest.raises(ValueError):
        vault.unpack(data,"wrong-secret")
    with pytest.raises(ValueError):
        vault.match(dict(a,host="other"),vault.unpack(data,"portable-test"))


def test_checkpoint(tmp_path):
    p=tmp_path/"test.mbox"
    p.write_bytes(b"From sender\nSubject: 1\n\none\n\nFrom sender\nSubject: 2\n\ntwo\n")
    imp=Mock(ctx=Mock(id=5,job={},params=dict(path=str(p))),new=1,dup=0,errors=0,latest=0,deleted=0)
    pos=recovery.Position(imp)
    with p.open("rb") as f:
        assert pos.process(next(iter_mbox(f,pos)))
        pos.save(imp)
    imp.ctx.job["resume_state"]=imp.conn.execute.call_args.args[1][0].obj
    with p.open("rb") as f:
        f.seek(recovery.Position(imp).offset)
        assert [x.splitlines()[0] for x in iter_mbox(f)]==[b"Subject: 2"]
    p.write_bytes(b"changed")
    with pytest.raises(ValueError):
        recovery.Position(imp)
