import io
import time

from PIL import Image

from mailarchive import ocr
from mailarchive.extract import extract


def sample(fmt="TIFF"):
    data = io.BytesIO()
    Image.new("RGB", (410, 410), "white").save(data, format=fmt)
    return data.getvalue()


def test_broken_then_good(monkeypatch):
    monkeypatch.setattr(ocr.settings, "ocr_enabled", True)
    monkeypatch.setattr(ocr.settings, "ocr_min_image_bytes", 0)
    monkeypatch.setattr(ocr, "ocr_images", lambda paths, **kw: ("OK" if paths else "", "en"))
    for fmt in ("TIFF", "PNG"):
        data = sample(fmt)
        bad = extract("image/"+fmt.lower(), "test."+fmt, None, data[:len(data)//2])
        assert bad["status"] == "error" and "Image decoder" in bad["error"]
        good = extract("image/"+fmt.lower(), "test."+fmt, None, data)
        assert good["status"] == "done" and good["text"] == "OK"


def test_decoder_timeout(monkeypatch, tmp_path):
    (tmp_path/"image_decode.py").write_text("import time; time.sleep(60)")
    monkeypatch.setattr(ocr, "__file__", str(tmp_path/"ocr.py"))
    monkeypatch.setattr(ocr.settings, "ocr_enabled", True)
    monkeypatch.setattr(ocr.settings, "image_decode_timeout", 1)
    start = time.monotonic()
    result = extract("image/tiff", "timeout.tif", None, sample())
    assert result["status"] == "error" and "timeout" in result["error"]
    assert time.monotonic() - start < 10
