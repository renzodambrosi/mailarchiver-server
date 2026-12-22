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
        def select(self,name):assert name=="Sent"
        def uid_search(self,*args):return []
        def folders(self):return [dict(name="Sent",raw="Sent")]
        def _simple_command(self,*args):
            sent.append((*args,self.literal))
            return "OK",[]
    remote=Remote()
    remote.M=remote
    monkeypatch.setattr(imap,"Remote",lambda _:remote)
    monkeypatch.setattr(imap,"load_account",lambda _:dict(host="test",port=993,username="a"))
    monkeypatch.setattr(archive,"resolve_target_ids",lambda p:[8])
    monkeypatch.setattr(store,"load_raw",lambda cur,mid:raw)
    info=dict(seen=True,flagged=True,raw_sha256=hashlib.sha256(raw).hexdigest() if valid else "")
    info.update(stamp=None,mid=8,destination="Sent",sha=info["raw_sha256"],identity_key='["test", 993, "a"]',done=0)
    cur=SimpleNamespace(execute=lambda *args:SimpleNamespace(fetchone=lambda:info,fetchall=lambda:[info]))
    monkeypatch.setattr(imap.db,"conn",lambda:nullcontext(SimpleNamespace(execute=cur.execute,cursor=lambda:nullcontext(cur))))
    ctx=SimpleNamespace(id=1,params=dict(account_id=2,folder="Sent"),update=lambda **kwargs:None)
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


def test_tree_checkpoint_and_date(monkeypatch):
    from datetime import datetime,timezone
    from mailarchive.util import imap_utf7_encode
    stamp=datetime(2023,6,6,12,10,9,tzinfo=timezone.utc)
    messages={1:b"From: a\r\n\r\none",2:b"From: a\r\n\r\ntwo"}
    destination=imap_utf7_encode("Copy.Fatture.Città")
    plan=[]
    created=[]
    received=[]
    class Cursor:
        def execute(self,sql,args=()):
            self.rows=[]
            if sql.startswith("SELECT 1 FROM restore_plan") or sql.startswith("SELECT * FROM restore_plan"):
                self.rows=plan
            elif sql.startswith("SELECT e.raw_sha256"):
                self.rows=[dict(raw_sha256=store.sha256(messages[args[0]]),vfolder="Fatture/Città")]
            elif sql.startswith("INSERT INTO restore_plan"):
                plan.append(dict(zip(("job_id","mid","sha","destination","identity_key"),args),done=0))
            elif sql.startswith("SELECT seen"):
                self.rows=[dict(seen=True,flagged=False,stamp=stamp)]
            elif sql.startswith("UPDATE restore_plan"):
                plan[args[1]-1]["done"]=1
            elif sql.startswith("DELETE FROM restore_plan"):
                plan.clear()
            else:
                raise AssertionError(sql)
            return self
        def fetchone(self):return self.rows[0] if self.rows else None
        def fetchall(self):return self.rows.copy()
        def cursor(self):return nullcontext(self)
    class Remote:
        def connect(self):
            self.M=self
            return self
        def folders(self):return [dict(raw="INBOX",delim=".")]
        def create(self,name):
            created.append(name)
            return "OK",[]
        def select(self,name):assert name==destination
        def uid_search(self,*args):return [1] if received else []
        def fetch(self,*args):return [dict(body=received[-1])]
        def close(self):pass
        def _simple_command(self,*args):
            assert args[-1]=='"06-Jun-2023 12:10:09 +0000"'
            received.append(self.literal)
            if len(received)==2:
                raise ConnectionError("APPEND response lost")
            return "OK",[]
    monkeypatch.setattr(imap,"Remote",lambda _:Remote())
    monkeypatch.setattr(imap,"load_account",lambda _:dict(host="test",port=993,username="a"))
    monkeypatch.setattr(store,"load_raw",lambda cur,mid:messages[mid])
    monkeypatch.setattr(imap.db,"conn",lambda:nullcontext(Cursor()))
    ctx=SimpleNamespace(id=1,params=dict(account_id=1,email_ids=[1,2],tree=True,folder="Copy"),update=lambda **kw:None)
    with pytest.raises(ConnectionError):
        imap.restore_job(ctx)
    assert created==['"'+destination+'"'] and [r["done"] for r in plan]==[1,0]
    assert imap.restore_job(ctx)[0]==dict(restored=0,skipped=2)
    assert not plan and received==list(messages.values())


def test_transport():
    msg=b"Message-ID: <a>\nFrom: a@test\n\nbody"
    changed=b"Received: by mx\r\n\tmore\r\n"+msg.replace(b"\n",b"\r\n")+b"\r\n"
    assert imap.transport_normalized(msg)==imap.transport_normalized(changed)
    assert imap.transport_normalized(msg)!=imap.transport_normalized(changed+b"other")
