from .public_url import PUBLIC
import base64
import hashlib
import os


def _bool(v: str | None, default=False) -> bool:
    if v is None or v == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on", "si", "sì")


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


# Mappa ISO 639-1 -> codice tesseract
ISO_TO_TESS = {
    "it": "ita", "en": "eng", "fr": "fra", "de": "deu", "es": "spa", "pt": "por",
    "nl": "nld", "pl": "pol", "ro": "ron", "sv": "swe", "da": "dan", "fi": "fin",
    "cs": "ces", "hu": "hun", "el": "ell", "ru": "rus", "tr": "tur", "hr": "hrv",
    "sl": "slv", "sk": "slk", "no": "nor", "nb": "nor", "uk": "ukr", "ca": "cat",
}

# Configurazione Postgres per text search per lingua (usata per lo stemming)
ISO_TO_PGCFG = {
    "it": "italian", "en": "english", "fr": "french", "de": "german", "es": "spanish",
    "pt": "portuguese", "nl": "dutch", "sv": "swedish", "da": "danish", "fi": "finnish",
    "hu": "hungarian", "ro": "romanian", "ru": "russian", "tr": "turkish", "no": "norwegian",
}


class Settings:
    def __init__(self):
        e = os.environ.get
        self.db_dsn = e("DATABASE_URL") or (
            f"postgresql://{e('POSTGRES_USER', 'mailarchive')}:{e('POSTGRES_PASSWORD', 'mailarchive')}"
            f"@{e('POSTGRES_HOST', 'db')}:{e('POSTGRES_PORT', '5432')}/{e('POSTGRES_DB', 'mailarchive')}"
        )
        self.data_dir = e("DATA_DIR", "/data")
        # Cartelle di import: montate in sola lettura su /import/1../import/4 (vedi docker-compose)
        self.import_roots = []
        for i in range(1, 9):
            cpath = f"/import/{i}"
            host = e(f"IMPORT_DIR_{i}", "")
            if host and os.path.isdir(cpath):
                self.import_roots.append({"id": str(i), "path": cpath, "label": host})
        if e("TENANT_HOME"):
            self.import_roots = [{"id":"1","path":os.path.join(e("TENANT_HOME"),"import"),"label":"Import"}]
            for i in range(2,10):
                folder=os.path.join(e("TENANT_HOME"),f"import{i}")
                if os.path.isdir(folder) and not os.path.islink(folder):
                    self.import_roots.append({"id":str(i),"path":folder,"label":f"Import {i}"})
        self.work_dir = e("WORK_DIR", "/work")  # spazio temporaneo (conversione PST, archivi zip)
        self.export_dir = e("EXPORT_DIR_INTERNAL", "/export")
        self.tz = e("TZ", "Europe/Rome")

        self.web_user = e("WEB_USER", "")
        self.web_password = e("WEB_PASSWORD", "")

        self.lang_priority = [x.strip().lower() for x in e("LANG_PRIORITY", "it,en,fr,de").split(",") if x.strip()]
        self.ocr_enabled = _bool(e("OCR_ENABLED"), True)
        self.ocr_min_image_bytes = _int("OCR_MIN_IMAGE_BYTES", 15000)
        self.image_decode_timeout = max(1, _int("IMAGE_DECODE_TIMEOUT", 30))
        self.ocr_image_timeout = max(1, _int("OCR_IMAGE_TIMEOUT", 30))
        self.ocr_min_image_px = _int("OCR_MIN_IMAGE_PX", 300)
        self.ocr_max_pdf_pages = _int("OCR_MAX_PDF_PAGES", 100)
        self.ocr_dpi = _int("OCR_DPI", 300)
        self.pdf_min_chars_per_page = _int("PDF_MIN_CHARS_PER_PAGE", 40)
        self.extract_workers = _int("EXTRACT_WORKERS", 2)
        self.extract_timeout = _int("EXTRACT_TIMEOUT", 600)
        self.max_index_chars = _int("MAX_INDEX_CHARS", 2_000_000)
        self.max_extract_bytes = _int("MAX_EXTRACT_BYTES", 200 * 1024 * 1024)
        self.tika_url = e("TIKA_URL", "http://tika:9998").rstrip("/")

        self.dedup_mode = e("DEDUP_MODE", "message-id").lower()  # message-id | hash
        self.ms_client_id = e("MS_CLIENT_ID", "")
        self.ms_tenant = e("MS_TENANT", "common")
        # Deve coincidere con un Redirect URI registrato nell'app Entra (piattaforma "Mobile and desktop")
        self.ms_redirect_uri = e("MS_REDIRECT_URI", "") or \
            PUBLIC + "/api/oauth/ms/callback"
        self.imap_reconnect_minutes = max(0, _int("IMAP_RECONNECT_MINUTES", 30))  # 0 = never
        self.imap_exclude_folders = [x.strip() for x in e("IMAP_EXCLUDE_FOLDERS", "\\Trash,\\Junk").split(",") if x.strip()]

        secret = e("SECRET_KEY", "") or "insecure-default-change-me"
        self.fernet_key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest())

    @property
    def tess_priority(self) -> list[str]:
        return [ISO_TO_TESS[c] for c in self.lang_priority if c in ISO_TO_TESS]


settings = Settings()
