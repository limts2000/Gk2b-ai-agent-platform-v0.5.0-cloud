# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    GK2B_ENV=cloud \
    HOST=0.0.0.0 \
    PORT=8080

WORKDIR /app
COPY requirements-cloud.txt ./
RUN pip install -r requirements-cloud.txt

COPY app ./app
COPY db ./db
COPY scripts ./scripts

# Non-root user; /app/data is the only writable path (tile cache, local fallback DB,
# model registry). Mount a volume or emptyDir there when the root FS is read-only.
RUN useradd --create-home --uid 10001 appuser \
 && mkdir -p /app/data/tile-cache \
 && chown -R appuser:appuser /app/data
USER 10001

EXPOSE 8080
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"

# The server handles SIGTERM itself (readiness off -> drain -> stop).
CMD ["python", "app/server.py"]
