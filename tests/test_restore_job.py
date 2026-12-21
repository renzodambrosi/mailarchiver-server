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
        def _simple_command(self,*args):
            sent.append((*args,self.literal))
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
        assert sent==[('APPEND','"Sent"',r'(\Seen \Flagged)',raw)]
    else:
        with pytest.raises(ValueError,match="SHA-256"):imap.restore_job(ctx)
        assert not sent


def test_append_on_wire():
    import imaplib
    import socketserver
    from threading import Thread
    originals=[b"From: a@test\n\nLF\n",b"X: 1\r\n\r\nA\rB\x00\xff\nZ",b"X: 1\r\n\r\nNo trailing newline"]
    received=[]
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.wfile.write(b"* OK test\r\n")
            while line:=self.rfile.readline():
                tag,cmd=line.split(b" ",1)
                if cmd.startswith(b"CAPABILITY"):
                    self.wfile.write(b"* CAPABILITY IMAP4rev1\r\n")
                if cmd.startswith(b"APPEND"):
                    self.wfile.write(b"+ ready\r\n")
                    received.append(self.rfile.read(int(cmd.split(b"{")[-1].split(b"}")[0])))
                    assert self.rfile.read(2)==b"\r\n"
                self.wfile.write(tag+b" OK done\r\n")
                if cmd.startswith(b"LOGOUT"):
                    return
    with socketserver.TCPServer(("127.0.0.1",0),Handler) as server:
        Thread(target=server.handle_request,daemon=True).start()
        with imaplib.IMAP4(*server.server_address,timeout=5) as client:
            client.login("tester","fixture")
            for raw in originals:
                assert imap.append_original(client,"INBOX","",raw)[0]=="OK"
    assert received==originals
