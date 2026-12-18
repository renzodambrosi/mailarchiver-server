from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest

from mailarchive import diagnostics as d
from mailarchive.filters import describe, action_detail


@pytest.fixture
def english():
    token = d._en.set(True)
    yield
    d._en.reset(token)


def test_diagnostic_languages():
    app = FastAPI()
    d.install(app)

    @app.get("/")
    def check():
        raise HTTPException(400,"Formato non valido")

    with TestClient(app) as c:
        assert c.get("/",headers={"Accept-Language":"it-IT,en;q=0.5"}).json()["detail"]=="Formato non valido"
        assert c.get("/",headers={"Accept-Language":"en-GB"}).json()["detail"]=="Invalid format"
        c.cookies.set("archive_lang","it")
        assert c.get("/").json()["detail"]=="Formato non valido"


def test_history(english):
    j = dict(message="nuove 2, già presenti 1, errori 0 · eliminati ignorati 3 · MSF senza posta 4 · filtri elaborati",
             log="2026-01-02 10:11:12 cartella Inviati: 2 nuovi\nRuntimeError: UIDVALIDITY cambiata\n",
             params={"name":"Formato non valido"})
    assert d.job(j)["message"]=="New 2, already archived 1, errors 0 · skipped deleted messages 3 · MSF files without mail 4 · filters processed"
    assert j["log"]=="2026-01-02 10:11:12 Folder Inviati: 2 new\nRuntimeError: UIDVALIDITY changed\n"
    assert j["params"]["name"]=="Formato non valido"
    assert d.tr("Simulazione: 2 messaggi sul server corrispondono a 2 email archiviate; 0 non trovate sul server; 1 della selezione sono nel cestino locale")=="Dry run: 2 server messages match 2 archived messages, 0 not found on the server, 1 selected messages are in local trash"


def test_preserve_values(english):
    assert d.tr("ERRORE cartella {1}: hash non corrispondente")=="ERROR cartella {1}: Hash mismatch"
    assert d.tr("external response {code}")=="external response {code}"
    assert describe({"q":"Oggetto","adv":[dict(field="subject",value="Testo")]})=='Anywhere "Oggetto" · Subject contains "Testo"'
    assert action_detail({"type":"assign","params":{"folder":"Avvio","exclusive":True}}, {})=="Avvio (only this folder)"


def test_catalog_placeholders(english):
    for key, parts, target in d._templates:
        args = [str(n) for n in range(len(parts)-1)]
        assert d.tr(key.format(*args)) == target.format(*args), key
