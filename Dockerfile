# syntax=docker/dockerfile:1

# ---- stage 1: build the Angular frontend ----
FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npx ng build --configuration production

# ---- stage 2: Python runtime ----
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    JOBHUB_DATA=/app/data
WORKDIR /app

COPY requirements.txt .
# libatomic1 is needed by Playwright's bundled Node driver on slim images.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && pip install -r requirements.txt \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

FROM base AS runtime
COPY app/ app/
COPY tests/ tests/
COPY scripts/ scripts/
COPY pytest.ini .
COPY --from=frontend /build/dist/frontend/browser app/static

RUN useradd --create-home --uid 1000 jobhub \
    && mkdir -p /app/data /dbdata \
    && chown -R jobhub:jobhub /app /ms-playwright /dbdata
USER jobhub

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"

# 0.0.0.0 inside the container; docker-compose.yml publishes it on 127.0.0.1 only.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
