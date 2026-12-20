import base64
import hashlib
import json
import sqlite3
import zlib
from unittest.mock import MagicMock

import pytest
from mailarchive import imap_client, light, ocr, store


@pytest.mark.parametrize("end,advances",[(None,True),("2026-03-30",False)])
def test_manual_start_cursor(monkeypatch,end,advances):
    account=dict(id=5,last_sync_at=None,provider="generic",enabled=False,auth_type="password",
                 host="imap.invalid",username="test",port=993,retention_days=0,retention_mode="trash",retention_scope="all")
    ctx=MagicMock()
    ctx.params=dict(account_id=5,date_from="2026-03-29",date_to=end)
    db=MagicMock()
    remote=MagicMock(is_gmail=False)
    remote.folders.return_value=[]
    monkeypatch.setattr(imap_client,"load_account",lambda aid:account)
    monkeypatch.setattr(imap_client,"Remote",lambda acc:MagicMock(connect=lambda:remote))
    monkeypatch.setattr(imap_client.db,"conn",db)
    imap_client.sync_job(ctx)
    assert any("SET sync_cursor" in c.args[0] for c in db.return_value.__enter__.return_value.execute.call_args_list)==advances


def test_language_retry_shares_budget(monkeypatch):
    monkeypatch.setattr(ocr.shutil,"which",lambda _:True)
    monkeypatch.setattr(ocr,"priority_langs",lambda:["ita","eng"])
    monkeypatch.setattr(ocr,"available_langs",lambda:{"ita","eng"})
    monkeypatch.setattr(ocr,"detect_lang_conf",lambda s:("it",1))
    monkeypatch.setattr(ocr.settings,"ocr_image_timeout",30)
    now=[0]
    budgets=[]
    monkeypatch.setattr(ocr.time,"monotonic",lambda:now[0])
    def run(p,langs,deadline):
        budgets.append((p,deadline-now[0]))
        now[0]+=10
        return "short"
    monkeypatch.setattr(ocr,"tesseract",run)
    ocr.ocr_images(["a","b"])
    assert budgets==[("a",30),("b",30),("a",20),("b",20)]
    budgets.clear()
    ocr.ocr_images(["c"],deadline=now[0]+15)
    assert budgets==[("c",15),("c",5)]


@pytest.mark.parametrize("width",[1,76,151])
def test_segment_blocks(monkeypatch,width):
    monkeypatch.setattr(light,"BLOCK",9)
    blob=bytes(range(250))
    enc=base64.b64encode(blob)
    raw=b"head"+b"\r\n".join(enc[i:i+width] for i in range(0,len(enc),width))+b"\nend"
    src=sqlite3.connect(":memory:")
    src.execute("CREATE TABLE blobs(sha256 TEXT, data BLOB)")
    src.execute("INSERT INTO blobs VALUES('hash',?)",(blob,))
    msg=dict(id=1,skel=zlib.compress(b"headend"),raw_size=len(raw),raw_sha256=hashlib.sha256(raw).hexdigest(),
             segs=json.dumps([dict(h="hash",o=4,l=width,e="\r\n",s="\n")]))
    assert light.rebuild(src,msg)==raw
    with pytest.raises(ValueError):
        light.rebuild(src,dict(msg,raw_size=len(raw)-1))
    with pytest.raises(ValueError):
        light.rebuild(src,dict(msg,raw_sha256="bad"))


def test_download_split_quartets(monkeypatch):
    raw=bytes(range(245))
    data=base64.encodebytes(raw)
    monkeypatch.setattr(store,"body_chunks",lambda *a:(data[i:i+7] for i in range(0,len(data),7)))
    assert b"".join(store.attachment_blocks(None,1,"2",1,"base64"))==raw
