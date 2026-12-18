FROM python:3.12-slim-bookworm

# Lingue OCR installate (codici pacchetto tesseract-ocr-*). Personalizzabile con --build-arg / TESS_LANGS nel .env
ARG TESS_LANGS="ita eng fra deu spa por nld"
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

RUN sed -i "s@http://deb.debian.org@https://deb.debian.org@g" /etc/apt/sources.list.d/debian.sources && apt-get update && apt-get install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-osd $(for l in $TESS_LANGS; do echo tesseract-ocr-$l; done) \
      poppler-utils ghostscript pst-utils libreoffice-writer libreoffice-calc libreoffice-impress libreoffice-draw fonts-dejavu-core libmagic1 ca-certificates tini \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY mailarchive ./mailarchive

ARG APP_UID=1000
RUN useradd -u ${APP_UID} -m archive && mkdir -p /data /work /export /renderer && chown archive /data /work /export /renderer
ENTRYPOINT ["/usr/bin/tini","-g","--"]
CMD ["python","-m","mailarchive.gateway"]
