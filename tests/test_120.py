import base64
import io
import sqlite3
import importlib.util
from pathlib import Path

import pytest
from nacl.secret import SecretBox

from mailarchive.importers.files import emlx_stream
from mailarchive.light import unseal
from mailarchive.re2_search import compile_regex


def test_emlx_inside_tar():
    assert emlx_stream(io.BytesIO(b"3\nabc<xml/>"))==b"abc"
    with pytest.raises(ValueError):
        emlx_stream(io.BytesIO(b"8\nabc"))


def test_re2():
    assert compile_regex("^(one|two)$").search("TWO")
    for expr in ("(?=word)", "à"*1025):
        with pytest.raises(ValueError):
            compile_regex(expr)


def test_migration_with_simulated_windows_profile(tmp_path):
    script=Path(__file__).resolve().parents[1]/"tools/windows_migration.py"
    spec=importlib.util.spec_from_file_location("migration",script)
    migration=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    source=tmp_path/"original.sqlite"
    dest=tmp_path/"migration.sqlite"
    key=tmp_path/"credentials.key"
    with sqlite3.connect(source) as db:
        for t in ("email_locations","emails","parts","blobs","filters","account_folders"):
            db.execute(f"CREATE TABLE {t}(id)")
        db.execute("CREATE TABLE accounts(id,secret_enc,oauth_enc)")
        db.execute("INSERT INTO accounts VALUES(1,?,NULL)",(base64.b64encode(b"fixture").decode(),))
    original=source.read_bytes()
    migration.convert(source,dest,key,lambda data:b"test-"+data)
    assert source.read_bytes()==original
    with sqlite3.connect(dest) as db:
        value=db.execute("SELECT secret_enc FROM accounts").fetchone()[0]
        assert unseal(value,SecretBox(key.read_bytes()))=="test-fixture"
