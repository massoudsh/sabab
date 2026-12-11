# syntax=docker/dockerfile:1

# ---- build stage: resolve Python dependencies once ----
FROM python:3.12-slim AS builder

# Slow links: give pip time and retries instead of aborting a large download.
# The BuildKit cache mount below keeps wheels between builds, so a rebuild
# reuses pandas/pyarrow instead of downloading ~65 MB again.
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=180 \
    PIP_RETRIES=10

# Point this at a regional mirror if PyPI is slow, e.g.
#   docker compose build --build-arg PIP_INDEX_URL=https://mirror.example/simple
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=${PIP_INDEX_URL}

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"

# Layer 1: the large binary wheels (~65 MB on ARM). Isolated so that changing
# any small dependency below does not invalidate or re-download them.
# --only-binary forbids source builds: a compile here would take far longer
# than the download and needs a toolchain we deliberately do not ship.
COPY backend/requirements-heavy.txt /tmp/requirements-heavy.txt
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked \
    pip install --only-binary=:all: -r /tmp/requirements-heavy.txt

# Layer 2: everything else (small, pure-Python or small wheels).
COPY backend/requirements.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip,sharing=locked \
    pip install --only-binary=:all: -r /tmp/requirements.txt

# ---- runtime stage ----
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}"

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
COPY backend /app/backend
COPY frontend /app/frontend
COPY landing /app/landing

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin appuser \
    && mkdir -p /app/backend/data \
    && chown -R appuser:appuser /app

USER appuser
WORKDIR /app/backend

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
