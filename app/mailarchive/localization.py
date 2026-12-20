"""Translate templates only. Never pass mail, user data or API responses through substitutions."""
import re
from .public_url import LANG_COOKIE, PREFIX
import json
from pathlib import Path
from functools import lru_cache
from fastapi.responses import Response

ROOT=Path(__file__).parent
labels=json.loads((ROOT/"en.json").read_text())
scripts=json.loads((ROOT/"en-js.json").read_text())
tokens=re.compile('|'.join(map(re.escape,sorted(scripts,key=len,reverse=True))))
html_tokens=re.compile(r'(?<=>)[^<>]+(?=<)|(?<=title=")[^"]+|(?<=placeholder=")[^"]+|(?<=aria-label=")[^"]+')


@lru_cache(maxsize=32)
def render(name,en):
    text = _localized(name, en).replace("__VERSION__", (ROOT/"VERSION").read_text().strip())
    return text.replace("__APP__", PREFIX).replace("__LANG_COOKIE__", LANG_COOKIE)


def _localized(name,en):
    text=(ROOT/"static"/name).read_text()
    if not en or name in ("preferences.js","attachments.js"):
        return text
    if name.endswith(".html"):
        def replace(m):
            raw=m.group()
            key=raw.strip()
            if key.startswith("Carica il backup SQLite"):return "Upload the SQLite backup or enter its server path. For Linux and macOS credentials also choose credentials.key. On Windows first use tools/windows_migration.py with your original profile. Without the key you need to reauthorize accounts. New accounts stay disabled. Filters stay disabled unless you explicitly restore their active state."
            if key.startswith(": immagini, documenti"):return ": images, Office files or PDF scans processed by optical character recognition."
            if key.startswith("Si apre la pagina"):return "Microsoft sign-in opens in another tab. Complete authorization and return to Mail Archiver."
            return raw.replace(key,labels[key]) if key in labels else raw
        return html_tokens.sub(replace,text).replace('lang="it"','lang="en"')
    return tokens.sub(lambda m:scripts[m.group()],text)


def english(req):
    locale=req.cookies.get(LANG_COOKIE,"auto")
    if locale not in ("it","en"):
        locale=req.headers.get("accept-language","en").lower().split(",")[0].split("-")[0].split(";")[0]
    return locale != "it"


def template(req,name,status=200):
    return Response(render(name,english(req)),status_code=status,
                    media_type="text/html" if name.endswith(".html") else "application/javascript",
                    headers={"Vary":"Cookie, Accept-Language"})
