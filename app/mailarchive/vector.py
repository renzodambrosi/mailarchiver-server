"""Estrazione del testo da formati vettoriali/CAD: SVG, PostScript/EPS, DXF.

- SVG: testo degli elementi <text>, <title>, <desc> e dei riquadri di testo Inkscape (flowRoot).
- PostScript/EPS (e .ai PostScript): testo con Ghostscript (txtwrite); se è poco (testo convertito
  in tracciati) la pagina viene rasterizzata con Ghostscript e passata all'OCR.
- DXF (AutoCAD, formato testuale): testi di TEXT, MTEXT, ATTRIB, ATTDEF, DIMENSION, MLEADER,
  con rimozione dei codici di formattazione di MTEXT.
"""
from __future__ import annotations

import glob
import gzip
import io
import os
import re
import subprocess
import tempfile

from .config import settings

SVG_TYPES = {"image/svg+xml", "image/svg", "image/svg-xml", "text/svg"}
PS_TYPES = {"image/x-eps", "image/eps", "application/eps", "application/x-eps", "application/postscript",
            "image/x-postscript", "application/x-postscript", "image/x-ps"}
DXF_TYPES = {"image/vnd.dxf", "image/x-dxf", "application/dxf", "application/x-dxf", "application/x-autocad",
             "image/x-autocad", "drawing/x-dxf"}


def kind_of(ct: str, filename: str | None, data: bytes) -> str | None:
    """'svg' | 'ps' | 'dxf' | None, guardando tipo dichiarato, estensione e contenuto."""
    ext = os.path.splitext(filename or "")[1].lower()
    head = data[:2048]
    if ct in SVG_TYPES or ext in (".svg", ".svgz"):
        return "svg"
    if ct in PS_TYPES or ext in (".eps", ".epsf", ".epsi", ".ps"):
        return "ps" if not head.startswith(b"%PDF") else None
    if ext == ".ai" and head.startswith(b"%!PS"):
        return "ps"
    if ct in DXF_TYPES or ext == ".dxf":
        return "dxf"
    if head.startswith((b"%!PS", b"\xc5\xd0\xd3\xc6")):
        return "ps"
    if re.match(rb"\s*0\s*\r?\n\s*SECTION\s*\r?\n", head):
        return "dxf"
    if b"<svg" in head and (head.lstrip().startswith(b"<") or head.startswith(b"\xef\xbb\xbf")):
        return "svg"
    return None


# ----------------------------------------------------------------------
# SVG

def svg_text(data: bytes) -> str:
    from lxml import etree

    if data[:2] == b"\x1f\x8b":  # .svgz
        data = gzip.GzipFile(fileobj=io.BytesIO(data)).read(settings.max_extract_bytes)
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, recover=True,
                             load_dtd=False)
    root = etree.fromstring(data, parser)
    if root is None:
        return ""
    out: list[str] = []

    def local(el) -> str:
        t = el.tag
        return t.rsplit("}", 1)[-1] if isinstance(t, str) else ""

    for el in root.iter():
        name = local(el)
        if name in ("title", "desc", "text", "flowRoot"):
            # i tspan/flowPara sono già dentro itertext() dell'elemento contenitore
            if any(local(a) in ("text", "flowRoot") for a in el.iterancestors()):
                continue
            t = " ".join(s.strip() for s in el.itertext() if s and s.strip())
            if t:
                out.append(t)
    return "\n".join(out)


# ----------------------------------------------------------------------
# PostScript / EPS

def _gs(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dNOPROMPT", *args],
                          capture_output=True, timeout=settings.extract_timeout)


def ps_extract(data: bytes, eps: bool) -> tuple[str, bool, str | None]:
    """Ritorna (testo, ocr_usato, lingua)."""
    from .ocr import ocr_images

    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in.eps" if eps else "in.ps")
        with open(src, "wb") as f:
            f.write(data)
        crop = ["-dEPSCrop"] if eps else []
        r = _gs([*crop, "-sDEVICE=txtwrite", "-sOutputFile=-", src])
        text = r.stdout.decode("utf-8", "replace").strip()
        if r.returncode != 0 and not text:
            err = r.stderr.decode("utf-8", "replace").strip().splitlines()
            raise RuntimeError("Ghostscript: " + (err[-1] if err else f"codice {r.returncode}"))
        if len(text) >= settings.pdf_min_chars_per_page or not settings.ocr_enabled:
            return text, False, None
        # poco testo: probabilmente convertito in tracciati -> OCR della pagina renderizzata
        _gs([*crop, "-sDEVICE=pnggray", f"-r{settings.ocr_dpi}", f"-dLastPage={settings.ocr_max_pdf_pages}",
             "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4", f"-sOutputFile={os.path.join(td, 'p%03d.png')}", src])
        pages = sorted(glob.glob(os.path.join(td, "p*.png")))
        if not pages:
            return text, False, None
        ocr_text, lang = ocr_images(pages)
        if len(ocr_text.strip()) > len(text):
            return ocr_text, True, lang
        return text, False, None


# ----------------------------------------------------------------------
# DXF

DXF_TEXT_ENTITIES = {"TEXT", "MTEXT", "ATTRIB", "ATTDEF", "DIMENSION", "MLEADER", "MULTILEADER", "ARC_DIMENSION",
                     "RTEXT", "TOLERANCE"}
_MTEXT_FMT = re.compile(r"\\[ACcFfHhQqTtWwp][^;\\]*;|\\[LlOoKkNX]|\\S[^;]*;")


def _mtext_clean(s: str) -> str:
    s = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), s)
    s = s.replace("\\P", "\n").replace("\\~", " ")
    s = _MTEXT_FMT.sub("", s)
    s = s.replace("\\\\", "\\").replace("\\{", "\x01").replace("\\}", "\x02")
    s = s.replace("{", "").replace("}", "").replace("\x01", "{").replace("\x02", "}")
    s = re.sub(r"%%[cC]", "Ø", s)
    s = re.sub(r"%%[dD]", "°", s)
    s = re.sub(r"%%[pP]", "±", s)
    s = re.sub(r"%%[uUoO]", "", s)
    return s.strip()


def dxf_text(data: bytes) -> str:
    if data.startswith(b"AutoCAD Binary DXF"):
        raise ValueError("DXF binario: non contiene testo leggibile")
    from .extract import decode_text

    lines = decode_text(data, None).splitlines()
    out: list[str] = []
    entity = None
    buf: list[str] = []

    def flush():
        if entity in DXF_TEXT_ENTITIES and buf:
            t = _mtext_clean("".join(buf))
            if t and t != "<>":
                out.append(t)

    for i in range(0, len(lines) - 1, 2):
        code = lines[i].strip()
        val = lines[i + 1]
        if code == "0":
            flush()
            entity, buf = val.strip().upper(), []
        elif entity in DXF_TEXT_ENTITIES:
            # 3 = blocchi di continuazione MTEXT (vengono prima del gruppo 1), 1 = testo
            if code in ("3", "1"):
                buf.append(val)
            elif code == "304" and entity in ("MLEADER", "MULTILEADER"):  # testo del leader
                buf.append(val)
    flush()
    # testi duplicati (es. stesso cartiglio ripetuto) una sola volta, mantenendo l'ordine
    seen, uniq = set(), []
    for t in out:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return "\n".join(uniq)
