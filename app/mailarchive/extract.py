"""Estrazione del testo da ogni parte MIME (stile recoll + helper).

Ordine: tipi nativi (testo, html, email incorporate, pdf con pdftotext + OCR delle pagine
senza testo, immagini con OCR) e poi Apache Tika per tutto il resto (Office, OpenDocument,
RTF, archivi zip, epub, ...). Se Tika non risponde si usa un estrattore interno minimale.
"""
from __future__ import annotations

import io
import logging
import os
import re
import subprocess
import tempfile
import zipfile

import httpx

from . import mime_store as ms
from .config import settings
from .langdetect import detect_lang
from .ocr import ocr_image_bytes, ocr_pdf_pages
from .vector import dxf_text, kind_of, ps_extract, svg_text

try:
    from PIL import UnidentifiedImageError
except ImportError:  # pragma: no cover
    class UnidentifiedImageError(Exception):
        pass

log = logging.getLogger(__name__)

EXT_MIME = {
    ".pdf": "application/pdf", ".txt": "text/plain", ".csv": "text/csv", ".htm": "text/html", ".html": "text/html",
    ".eml": "message/rfc822", ".msg": "application/vnd.ms-outlook", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".png": "image/png", ".gif": "image/gif", ".tif": "image/tiff", ".tiff": "image/tiff", ".bmp": "image/bmp",
    ".webp": "image/webp", ".ics": "text/calendar", ".vcf": "text/vcard", ".xml": "text/xml", ".json": "text/plain",
    ".md": "text/plain", ".log": "text/plain",
}
IMAGE_OCR = {"image/jpeg", "image/png", "image/gif", "image/tiff", "image/bmp", "image/webp", "image/x-ms-bmp",
             "image/pjpeg", "image/jpg"}


def sniff_type(ct: str, filename: str | None, data: bytes) -> str:
    ct = (ct or "application/octet-stream").lower()
    ext = os.path.splitext(filename or "")[1].lower()
    if ct in ("application/octet-stream", "application/x-octet-stream", "binary/octet-stream",
              "application/unknown", "application/download", "application/force-download") or not ct:
        if ext in EXT_MIME:
            return EXT_MIME[ext]
        try:
            import magic

            return magic.from_buffer(data[:8192], mime=True) or ct
        except Exception:  # noqa: BLE001
            return ct
    if ext == ".pdf" and "pdf" not in ct:
        return "application/pdf"
    return ct


def decode_text(data: bytes, charset: str | None) -> str:
    for cs in (charset, "utf-8", "cp1252", "latin-1"):
        if not cs:
            continue
        try:
            return data.decode(cs)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", "replace")


def email_text(raw: bytes) -> str:
    from .store import body_nodes, fmt_addrs, html_to_text

    root = ms.parse(raw)
    h = root.hdr
    lines = [
        f"Da: {fmt_addrs(h.get_all('From') or [])}", f"A: {fmt_addrs(h.get_all('To') or [])}",
        f"Cc: {fmt_addrs(h.get_all('Cc') or [])}", f"Oggetto: {ms.hdecode(h.get('Subject'))}",
        f"Data: {ms.hdecode(h.get('Date'))}", "",
    ]
    plain, html = body_nodes(root)
    if plain is not None:
        lines.append(ms.text_of(plain))
    elif html is not None:
        lines.append(html_to_text(ms.text_of(html)))
    for n in root.walk():
        if n.is_attachment and n.content_type.startswith("text/"):
            lines.append(ms.text_of(n))
        elif n.is_attachment:
            lines.append(f"[allegato: {n.filename}]")
    return "\n".join(lines)


def pdf_extract(data: bytes) -> tuple[str, bool, str | None]:
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "doc.pdf")
        with open(p, "wb") as f:
            f.write(data)
        r = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", p, "-"], capture_output=True,
                           timeout=settings.extract_timeout)
        text = r.stdout.decode("utf-8", "replace")
        pages = text.split("\f")
        if pages and not pages[-1].strip():
            pages = pages[:-1]
        if r.returncode != 0 and not pages:
            pages = []
        if not pages:
            info = subprocess.run(["pdfinfo", p], capture_output=True, text=True, timeout=60).stdout
            m = re.search(r"Pages:\s+(\d+)", info)
            pages = [""] * (int(m.group(1)) if m else 0)
        weak = [i + 1 for i, t in enumerate(pages) if len(t.strip()) < settings.pdf_min_chars_per_page]
        did_ocr, lang = False, None
        if settings.ocr_enabled and weak:
            res, lang = ocr_pdf_pages(p, weak)
            for pg, t in res.items():
                if t.strip():
                    pages[pg - 1] = t
                    did_ocr = True
        return "\n\f".join(pages), did_ocr, lang


def tika_extract(data: bytes, filename: str | None, ct: str) -> str:
    headers = {"Accept": "application/json", "X-Tika-OCRskipOcr": "true", "X-Tika-PDFOcrStrategy": "no_ocr"}
    if ct and ct != "application/octet-stream":
        headers["Content-Type"] = ct
    if filename:
        headers["Content-Disposition"] = f'attachment; filename="{filename.encode("ascii", "replace").decode()}"'
    r = httpx.put(f"{settings.tika_url}/rmeta/text", content=data, headers=headers,
                  timeout=settings.extract_timeout)
    r.raise_for_status()
    parts = []
    for doc in r.json():
        name = doc.get("resourceName") or doc.get("X-TIKA:embedded_resource_path") or \
            doc.get("tk:embedded_resource_path")
        content = doc.get("X-TIKA:content") or doc.get("tk:content") or ""
        if isinstance(content, list):
            content = "\n".join(content)
        content = content.strip()
        if content:
            if parts and name:
                parts.append(f"\n[{name}]\n")
            parts.append(content)
    return "\n".join(parts)


def native_office(data: bytes, filename: str | None) -> str:
    """Estrattore di riserva per formati OOXML / ODF (file zip con XML)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        return ""
    names = z.namelist()
    targets = [n for n in names if re.match(
        r"(word/(document|header\d*|footer\d*|footnotes)\.xml|xl/sharedStrings\.xml|xl/worksheets/sheet\d+\.xml|"
        r"ppt/slides/slide\d+\.xml|content\.xml)$", n)]
    if not targets:  # archivio zip generico: elenco file
        return "\n".join(names)
    out = []
    for n in targets:
        xml = z.read(n).decode("utf-8", "replace")
        xml = re.sub(r"</(w:p|a:p|text:p|text:h|row)>", "\n", xml)
        out.append(re.sub(r"<[^>]+>", " ", xml))
    txt = "\n".join(out)
    import html as _h

    return re.sub(r"[ \t]+", " ", _h.unescape(txt))


def extract(ct: str, filename: str | None, charset: str | None, data: bytes) -> dict:
    """Ritorna dict(text, lang, method, ocr, status, error)."""
    res = {"text": None, "lang": None, "method": None, "ocr": False, "status": "done", "error": None}
    if not data:
        res["status"] = "skipped"
        return res
    if len(data) > settings.max_extract_bytes:
        res.update(status="skipped", error=f"oltre MAX_EXTRACT_BYTES ({len(data)} byte)")
        return res
    t = sniff_type(ct, filename, data)
    from .store import html_to_text

    try:
        if t == "text/html" or t == "application/xhtml+xml":
            res.update(text=html_to_text(decode_text(data, charset)), method="html")
        elif t.startswith("text/"):
            res.update(text=decode_text(data, charset), method="text")
        elif t in ("message/rfc822", "message/global") or (filename or "").lower().endswith(".eml"):
            res.update(text=email_text(data), method="email")
        elif t in ("application/vnd.ms-outlook", "application/x-ole-storage") and \
                (filename or "").lower().endswith(".msg"):
            from .importers.files import msg_to_eml

            res.update(text=email_text(msg_to_eml(data)), method="msg")
        elif vector_kind := kind_of(t, filename, data):
            if vector_kind == "svg":
                res.update(text=svg_text(data), method="svg")
            elif vector_kind == "dxf":
                res.update(text=dxf_text(data), method="dxf")
            else:
                eps = (b"EPSF" in data[:200] or data[:4] == b"\xc5\xd0\xd3\xc6"
                       or (filename or "").lower().endswith((".eps", ".epsf", ".epsi")))
                text, did_ocr, lang = ps_extract(data, eps=eps)
                res.update(text=text, method="ghostscript" + ("+ocr" if did_ocr else ""), ocr=did_ocr, lang=lang)
        elif t == "application/pdf":
            text, did_ocr, lang = pdf_extract(data)
            res.update(text=text, method="pdftotext" + ("+ocr" if did_ocr else ""), ocr=did_ocr, lang=lang)
        elif t in IMAGE_OCR or t.startswith("image/"):
            if not settings.ocr_enabled:
                res.update(status="skipped", error="OCR disabilitato")
            elif len(data) < settings.ocr_min_image_bytes:
                res.update(status="skipped", error="immagine troppo piccola per OCR")
            else:
                try:
                    text, lang = ocr_image_bytes(data)
                    res.update(text=text, lang=lang, method="ocr", ocr=True)
                except UnidentifiedImageError:
                    # formato immagine che Pillow non legge (WMF, EMF, HEIC, ...): si prova con Tika
                    try:
                        text = tika_extract(data, filename, t)
                    except Exception:  # noqa: BLE001
                        text = ""
                    if text.strip():
                        res.update(text=text, method="tika")
                    else:
                        res.update(status="skipped", error=f"formato immagine non leggibile per l'OCR ({t})")
                except OSError as exc:
                    res.update(status="error", method="ocr", error=str(exc)[:1000])
        else:
            try:
                res.update(text=tika_extract(data, filename, t), method="tika")
            except Exception as e:  # noqa: BLE001
                log.info("Tika unavailable (%s), using built-in extractor", e)
                res.update(text=native_office(data, filename), method="native")
    except subprocess.TimeoutExpired:
        res.update(status="error", error="timeout")
    except Exception as e:  # noqa: BLE001
        log.exception("Extraction failed")
        res.update(status="error", error=str(e)[:1000])

    from .office import identify,TARGET
    ext=identify(filename,t,data)
    if ext:
        if not (res["text"] or "").strip():
            try:
                from pathlib import Path
                with tempfile.TemporaryDirectory() as td:
                    root = Path(td)
                    src = root/("source"+ext)
                    src.write_bytes(data)
                    subprocess.run(["libreoffice", "-env:UserInstallation="+(root/"profile").as_uri(),
                        "--headless","--convert-to","pdf","--outdir",td,str(src)],
                        capture_output=True, timeout=settings.extract_timeout,check=True)
                    text, used, lang = pdf_extract((root/"source.pdf").read_bytes())
                    res.update(text=text,ocr=used,lang=lang,status="done",error=None,method="libreoffice")
            except Exception:
                log.info("LibreOffice conversion failed")
        if settings.ocr_enabled and ext not in (".svg",".dxf",".eps",".ps",".svgz",".wmf",".emf") and (not zipfile.is_zipfile(io.BytesIO(data)) or ext in (".pages",".numbers",".key",".vsdx",".vsdm")):
            from pathlib import Path
            target=TARGET[ext]
            try:
                with tempfile.TemporaryDirectory() as td:
                    root=Path(td)
                    src=root/("office"+ext)
                    src.write_bytes(data)
                    subprocess.run(["libreoffice","-env:UserInstallation="+(root/"profile").as_uri(),
                        "--headless","--convert-to",target,"--outdir",td,str(src)],
                        capture_output=True,timeout=settings.extract_timeout,check=True)
                    data=src.with_suffix("."+target).read_bytes()
            except Exception:
                log.info("Legacy Office images unavailable")
        if settings.ocr_enabled and zipfile.is_zipfile(io.BytesIO(data)):
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    left=int(os.getenv("OCR_MAX_OFFICE_IMAGES","100"))
                    seen=set()
                    for item in archive.infolist():
                        if left<=0:
                            break
                        if not item.filename.lower().startswith(("word/media/","ppt/media/","xl/media/","pictures/","visio/media/")):
                            continue
                        if not settings.ocr_min_image_bytes<=item.file_size<=32*1024**2 or item.CRC in seen:
                            continue
                        seen.add(item.CRC)
                        left-=1
                        try:
                            text, lang=ocr_image_bytes(archive.read(item))
                        except Exception:
                            continue
                        if not res["ocr"]:
                            res["method"]=(res["method"] or "office")+"+ocr"
                        res.update(ocr=True,lang=res["lang"] or lang)
                        if text.strip():
                            res.update(text=((res["text"] or "")+"\n"+text)[:settings.max_index_chars],
                                       status="done",error=None)
            except (OSError,zipfile.BadZipFile):
                pass
    if res["text"]:
        res["text"] = res["text"].replace("\x00", "")[: settings.max_index_chars]
        if not res["lang"]:
            res["lang"] = detect_lang(res["text"][:5000])
    return res
