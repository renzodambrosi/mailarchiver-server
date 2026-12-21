"""Regression tests for the Light interchange path."""
import hashlib
import json
import os
import sqlite3
import tracemalloc
import zlib
from types import SimpleNamespace

import apsw
import pytest

from mailarchive import light,light_export,store,mime_store


def test_large_sqlite_export_bounded_memory(monkeypatch,tmp_path):
    block=os.urandom(1024**2)
    digest=hashlib.sha256()
    for _ in range(36):
        digest.update(block)
    row=dict(id=1,raw_size=36*len(block),raw_sha256=digest.hexdigest())
    out=apsw.Connection(str(tmp_path/"snapshot.db"))
    out.execute("CREATE TABLE emails(id INTEGER PRIMARY KEY,skel BLOB)")
    put=light_export.insert(out,"emails","id skel")
    monkeypatch.setattr(light_export.settings,"work_dir",str(tmp_path))
    def blocks(cur,eid,bounded):
        assert bounded
        for _ in range(36):
            yield block
    monkeypatch.setattr(store,"iter_raw",blocks)
    ctx=SimpleNamespace(check_cancel=lambda:None,bytes=0)
    tracemalloc.start()
    try:
        with out:
            light_export.put_large(out,None,row,put,ctx)
        peak=tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak<16*1024**2,peak
    result=hashlib.sha256()
    decoder=zlib.decompressobj()
    with out.blob_open("main","emails","skel",1,False) as stream:
        assert stream.length()>35*1024**2
        while data:=stream.read(65536):
            result.update(decoder.decompress(data))
    assert decoder.eof and digest.digest()==result.digest()
    assert ctx.bytes==row["raw_size"]
    out.close()


@pytest.mark.parametrize("width",[76,64,71,2000000])
def test_mime_bytes_cross_boundaries(width):
    data=os.urandom(2*1024**2+1)
    class Cursor:
        def execute(self,sql,params):
            start,length,_=params
            self.block=data[start-1:start-1+length]
            return self
        def fetchone(self):
            return {"block":self.block}
    params=dict(enc="b64",ll=width,eol="\r\n",suffix=" \n")
    assert b"".join(store.blob_stream(Cursor(),"test",params))==mime_store.expand_leaf(data,params)


def test_remap_smart_and_legacy():
    source=sqlite3.connect(":memory:")
    target=sqlite3.connect(":memory:")
    target.row_factory=sqlite3.Row
    class Dest:
        def execute(self,sql,params):
            return target.execute(sql.replace("%s","?"),params)
    dest=Dest()
    ctx=SimpleNamespace(check_cancel=lambda:None)
    assert light.restore_smart(source,dest,ctx)==0
    for c in (source,target):
        c.executescript("CREATE TABLE emails(id INTEGER PRIMARY KEY,raw_sha256 TEXT);"
                        "CREATE TABLE smart_folders(name TEXT PRIMARY KEY,criteria TEXT)")
    source.execute("INSERT INTO emails VALUES (8,'abc')")
    target.execute("INSERT INTO emails VALUES (3,'abc'),(8,'xyz')")
    target.execute("INSERT INTO smart_folders VALUES('Saved','{}')")
    rules=dict(adv=[dict(field="thread",value="8"),dict(field="duplicate_of",value="10")])
    source.execute("INSERT INTO smart_folders VALUES('Saved',?)",(json.dumps(rules),))
    assert light.restore_smart(source,dest,ctx)==1
    assert light.restore_smart(source,dest,ctx)==0
    saved=target.execute("SELECT criteria FROM smart_folders WHERE name='Saved (2)'").fetchone()
    assert [r["value"] for r in json.loads(saved[0])["adv"]]==["3","0"]
