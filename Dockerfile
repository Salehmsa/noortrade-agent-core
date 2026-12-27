# NoorTrade agent API image.
#
# The SQLite database is built INSIDE the image from the versioned CSVs, so
# every container serves exactly the data recorded in data/MANIFEST.json
# (the build fails if the CSVs do not match it). The database file is made
# read-only at the filesystem level too - a third barrier behind SQLite's
# read-only mode and the authorizer.

FROM python:3.12-slim AS builder
WORKDIR /build
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

FROM python:3.12-slim AS runtime
COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    STATE_DIR=/app/var

RUN useradd --create-home --shell /usr/sbin/nologin appuser
WORKDIR /app

COPY noortrade_agent ./noortrade_agent
COPY api ./api
COPY scripts/build_db.py ./scripts/build_db.py
COPY data/raw ./data/raw
COPY data/MANIFEST.json ./data/MANIFEST.json

RUN python scripts/build_db.py --check && \
    chmod 0444 data/noortrade.db && \
    mkdir -p var && chown appuser:appuser var

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health', timeout=3)" || exit 1

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
