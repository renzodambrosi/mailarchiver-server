"""Localize application diagnostics, never the surrounding mail or business data."""
from contextvars import ContextVar
import json
from pathlib import Path
import re

from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException
from starlette.requests import Request

from .localization import english

_en = ContextVar("diagnostics_en", default=False)
_catalog = json.loads(Path(__file__).with_name("diagnostics.en.json").read_text())
# Prefer specific phrases over generic ones such as "cartella {}".
_templates = sorted(
    ((key, key.split("{}"), value) for key, value in _catalog.items() if "{}" in key),
    key=lambda item: len(item[0]), reverse=True,
)
_prefixes = tuple(k for k in _catalog if k.endswith((": ", "IMAP ")))
_suffixes = (" · senza filtri", " · filtri elaborati", " (tolte dalle altre cartelle)")
_timestamp = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d |[\w.]+(?:Error|Exception): )")
_steps = re.compile(r"^(\d+) email · (?=1\) )")


class Language:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        token = _en.set(english(Request(scope)))
        try:
            await self.app(scope, receive, send)
        finally:
            _en.reset(token)


async def localized_exception(request, exc):
    if isinstance(exc.detail, str):
        exc = HTTPException(exc.status_code, tr(exc.detail), exc.headers)
    return await http_exception_handler(request, exc)


def install(app):
    app.add_middleware(Language)
    app.add_exception_handler(HTTPException, localized_exception)


def _values(text, parts):
    """Linear literal matching. Never interpret filenames or server replies as regex."""
    if not text.startswith(parts[0]) or not text.endswith(parts[-1]):
        return None
    pos = len(parts[0])
    values = []
    for separator in parts[1:-1]:
        end = text.find(separator, pos)
        if end < pos:
            return None
        values.append(text[pos:end])
        pos = end + len(separator)
    end = len(text) - len(parts[-1])
    if end < pos:
        return None
    values.append(text[pos:end])
    return values


def tr(text, depth=0):
    if not _en.get() or not text or depth > 5:
        return text
    if text in _catalog:
        return _catalog[text]
    if text.startswith(("'", '"')) and text.endswith(text[0]) and text[1:].startswith("account "):
        return text[0] + tr(text[1:-1], depth+1) + text[0]
    for prefix in _prefixes:
        if text.startswith(prefix):
            rest = text[len(prefix):]
            if prefix == "Simulazione: ":
                rest = tr(rest, depth+1)
            return _catalog[prefix] + rest
    for suffix in _suffixes:
        if text.endswith(suffix):
            return tr(text[:-len(suffix)], depth+1) + _catalog[suffix]
    if " · eliminati ignorati " in text:
        base, _, extra = text.partition(" · eliminati ignorati ")
        if base:
            return tr(base, depth+1) + tr(" · eliminati ignorati "+extra, depth+1)
    if " messaggi sul server corrispondono a " in text and "; " in text:
        base, *rest = text.split("; ")
        # The first semicolon belongs to the match summary.
        if len(rest) > 1:
            summary = tr(base+"; "+rest[0], depth+1)
            return summary + "".join(tr("; "+x, depth+1) for x in rest[1:])
    steps = _steps.match(text)
    if steps:
        parts = re.split(r" · (?=\d+\) )", text[steps.end():])
        return steps[1]+" messages · "+" · ".join(
            n+" "+tr(msg, depth+1) for n, msg in (s.split(" ",1) for s in parts))
    return _format(text, depth)


def _format(text, depth):
    for key, parts, target in _templates:
        args = _values(text, parts)
        if args is None:
            continue
        if key.startswith(("azione ", "--- azione ", "ERRORE ", "ricerca non valida:", "non trovato:")):
            args[-1] = tr(args[-1], depth+1)
        elif key.startswith("{} email {};"):
            args[1] = tr(args[1], depth+1)
        elif key.startswith("intervallo ("):
            args = [tr(v, depth+1) for v in args]
        elif key.endswith("(modalità {})"):
            args[-1] = tr(args[-1], depth+1)
        return target.format(*args)
    return text


def job(row):
    if _en.get():
        row["message"] = tr(row.get("message"))
        if row.get("log"):
            lines = []
            for line in row["log"].split("\n"):
                start = _timestamp.match(line)
                lines.append(start[0]+tr(line[start.end():]) if start else tr(line))
            row["log"] = "\n".join(lines)
        result = row.get("result")
        if isinstance(result, dict):
            for group in result.get("filters", []):
                group["message"]=tr(group.get("message"))
                for item in group["result"].get("steps", []):
                    item["message"]=tr(item.get("message"))
            for step in result.get("steps", []):
                step["message"] = tr(step.get("message"))
    return row
