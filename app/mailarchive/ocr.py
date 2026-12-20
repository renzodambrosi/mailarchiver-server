"""OCR con Tesseract e rilevamento della lingua.

Strategia: primo passaggio con le lingue di LANG_PRIORITY combinate, rilevamento della
lingua sul testo ottenuto; se la lingua è riconosciuta con sufficiente confidenza ed è
diversa dalla combinazione iniziale, si ripete l'OCR con la sola lingua rilevata.
Se non è riconoscibile si tiene il risultato con le lingue di priorità e si assume la prima.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import sys
import time
from pathlib import Path

from .config import ISO_TO_TESS, settings
from .langdetect import detect_lang_conf

log = logging.getLogger(__name__)
_available: set[str] | None = None
TESS_TO_ISO = {v: k for k, v in ISO_TO_TESS.items()}


def available_langs() -> set[str]:
    global _available
    if _available is None:
        try:
            r = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=30)
            _available = {l.strip() for l in r.stdout.splitlines()[1:] if l.strip()}
        except Exception:  # noqa: BLE001
            _available = set()
    return _available


def priority_langs() -> list[str]:
    av = available_langs()
    langs = [l for l in settings.tess_priority if l in av]
    return langs or (["eng"] if "eng" in av else sorted(av)[:1])


def tesseract(image_path: str, langs: list[str], deadline=None) -> str:
    timeout = settings.extract_timeout if deadline is None else deadline - time.monotonic()
    if timeout <= 0:
        raise subprocess.TimeoutExpired("tesseract", 0)
    r = subprocess.run(
        ["tesseract", image_path, "stdout", "-l", "+".join(langs), "--psm", "3"],
        capture_output=True, timeout=timeout,
    )
    return r.stdout.decode("utf-8", "replace")


def ocr_images(paths: list[str], deadline=None) -> tuple[str, str | None]:
    """OCR di più pagine/immagini con rilevamento lingua sul primo campione utile."""
    if not paths or not shutil.which("tesseract"):
        return "", None
    prio = priority_langs()
    av = available_langs()
    texts: list[str] = []
    chosen: list[str] | None = None
    lang_iso: str | None = None
    # Time spent processing other pages must not consume this page's budget.
    remaining={}
    def recognize(path,langs):
        start=time.monotonic()
        limit=start+remaining.get(path,settings.ocr_image_timeout)
        if deadline is not None:
            limit=min(limit,deadline)
        result=tesseract(path,langs,limit)
        remaining[path]=max(0,limit-time.monotonic())
        return result

    for i, p in enumerate(paths):
        if chosen is None:
            first = recognize(p, prio)
            sample = "\n".join(texts + [first])
            if len(sample.strip()) < 40 and i + 1 < len(paths):
                texts.append(first)
                continue
            iso, conf = detect_lang_conf(sample)
            tl = ISO_TO_TESS.get(iso or "")
            if iso and conf >= 0.5 and tl in av:
                chosen = [tl]
                lang_iso = iso
                if prio != chosen:
                    # ripeto le pagine già fatte con la lingua corretta
                    texts = [recognize(q, chosen) for q in paths[: i + 1]]
                else:
                    texts.append(first)
            else:
                chosen = prio
                lang_iso = TESS_TO_ISO.get(prio[0])
                texts.append(first)
        else:
            texts.append(recognize(p, chosen))
    if chosen is None:
        lang_iso = TESS_TO_ISO.get(prio[0]) if prio else None
    return "\n\f".join(t.strip() for t in texts), lang_iso


def ocr_image_bytes(data: bytes) -> tuple[str, str | None]:
    from PIL import UnidentifiedImageError

    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        (folder / "in").write_bytes(data)
        decoder = Path(__file__).resolve().with_name("image_decode.py")
        try:
            result = subprocess.run(
                [sys.executable, "-I", str(decoder), "in",
                 str(settings.ocr_max_pdf_pages), str(settings.ocr_min_image_px)],
                cwd=td, env={}, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                timeout=settings.image_decode_timeout)
        except subprocess.TimeoutExpired as exc:
            raise OSError(f"Image decoder timeout ({settings.image_decode_timeout}s)") from exc
        if result.returncode == 2:
            raise UnidentifiedImageError("Unsupported image")
        if result.returncode:
            detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
            reason = detail[-1][:300] if detail else f"exit {result.returncode}"
            raise OSError(f"Image decoder: {reason}")
        pages = [str(path) for path in sorted(folder.glob("*.png"))]
        return ocr_images(pages, deadline=time.monotonic() + settings.extract_timeout)


def ocr_pdf_pages(pdf_path: str, pages: list[int]) -> tuple[dict[int, str], str | None]:
    """OCR delle pagine indicate (1-based) di un PDF."""
    out: dict[int, str] = {}
    if not pages:
        return out, None
    with tempfile.TemporaryDirectory() as td:
        imgs = []
        for pg in pages[: settings.ocr_max_pdf_pages]:
            prefix = os.path.join(td, f"pg{pg}")
            subprocess.run(
                ["pdftoppm", "-r", str(settings.ocr_dpi), "-gray", "-png", "-f", str(pg), "-l", str(pg),
                 "-singlefile", pdf_path, prefix],
                capture_output=True, timeout=settings.extract_timeout,
            )
            if os.path.exists(prefix + ".png"):
                imgs.append((pg, prefix + ".png"))
        text, lang = ocr_images([p for _, p in imgs])
        for (pg, _), t in zip(imgs, text.split("\n\f")):
            out[pg] = t
    return out, lang
