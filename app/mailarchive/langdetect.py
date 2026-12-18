"""Rilevamento lingua (lingua-language-detector), limitato alle lingue utili."""
import logging
import threading

from .config import ISO_TO_TESS, settings

log = logging.getLogger(__name__)
_detector = None
_lock = threading.Lock()


def _get():
    global _detector
    if _detector is None:
        with _lock:
            if _detector is None:
                try:
                    from lingua import IsoCode639_1, LanguageDetectorBuilder

                    codes = []
                    for iso in set(ISO_TO_TESS) | set(settings.lang_priority):
                        c = getattr(IsoCode639_1, iso.upper(), None)
                        if c is not None:
                            codes.append(c)
                    _detector = LanguageDetectorBuilder.from_iso_codes_639_1(*codes).build()
                except Exception as e:  # noqa: BLE001
                    log.warning("Language unavailable: %s", e)
                    _detector = False
    return _detector or None


def detect_lang_conf(text: str) -> tuple[str | None, float]:
    """Ritorna (codice ISO 639-1, confidenza 0..1)."""
    text = (text or "").strip()
    if len(text) < 20:
        return None, 0.0
    d = _get()
    if d is None:
        return None, 0.0
    try:
        vals = d.compute_language_confidence_values(text[:5000])
        if not vals:
            return None, 0.0
        best = vals[0]
        lang = best.language.iso_code_639_1.name.lower()
        return lang, float(best.value)
    except Exception as e:  # noqa: BLE001
        log.debug("Detection failed: %s", e)
        return None, 0.0


def detect_lang(text: str, min_conf: float = 0.5) -> str | None:
    lang, conf = detect_lang_conf(text)
    return lang if conf >= min_conf else None
