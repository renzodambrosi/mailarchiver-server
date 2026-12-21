from contextlib import nullcontext
import hashlib
from types import SimpleNamespace
import pytest
from mailarchive import imap_client as imap,store,archive


@pytest.mark.parametrize("valid",[True,False])
def test_restore(monkeypatch,valid):
    raw=b"Message-ID: <test>\r\n\r\nhello\r\n"
    sent=[]
    class Remote:
        def connect(self):return self
        def close(self):pass
        def folders(self):return [dict(name="Sent",raw="Sent")]
        def append(self,*args):
            sent.append(args)
            return "OK",[]
    remote=Remote()
    remote.M=remote
    monkeypatch.setattr(imap,"Remote",lambda _:remote)
    monkeypatch.setattr(imap,"load_account",lambda _:dict())
    monkeypatch.setattr(archive,"resolve_target_ids",lambda p:[8])
    monkeypatch.setattr(store,"load_raw",lambda cur,mid:raw)
    info=dict(seen=True,flagged=True,raw_sha256=hashlib.sha256(raw).hexdigest() if valid else "")
    cur=SimpleNamespace(execute=lambda *args:SimpleNamespace(fetchone=lambda:info))
    monkeypatch.setattr(imap.db,"conn",lambda:nullcontext(SimpleNamespace(cursor=lambda:nullcontext(cur))))
    ctx=SimpleNamespace(params=dict(account_id=2,folder="Sent"),update=lambda **kwargs:None)
    if valid:
        assert imap.restore_job(ctx)[0]["restored"]==1
        assert sent==[('"Sent"',r'(\Seen \Flagged)',None,raw)]
    else:
        with pytest.raises(ValueError,match="SHA-256"):imap.restore_job(ctx)
        assert not sent
