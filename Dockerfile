FROM node:22-alpine AS frontend
WORKDIR /build
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build && node scripts/collect-licenses.mjs

FROM python:3.12-slim AS presets
ARG BUNDLE_PRESET_LOGOS=true
COPY channel_icon/ /bundled/
RUN mkdir -p /output/channel_icon && \
    if [ "$BUNDLE_PRESET_LOGOS" = "true" ]; then cp -a /bundled/. /output/channel_icon/; fi

FROM python:3.12-slim AS runtime
LABEL org.opencontainers.image.source="https://github.com/heavenke/IPTV_ChannelButler"
LABEL org.opencontainers.image.licenses="GPL-3.0-only"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app
WORKDIR /app

COPY requirements.txt ./
COPY LICENSE NOTICE.md ./
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY --from=presets /output/channel_icon/ ./channel_icon/
COPY --from=frontend /build/dist ./web/dist

RUN useradd --create-home --uid 10001 epgtool \
    && mkdir -p /app/data \
    && chown -R epgtool:epgtool /app

USER epgtool
EXPOSE 8000
STOPSIGNAL SIGTERM
HEALTHCHECK --start-period=30s --interval=15s --timeout=5s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
