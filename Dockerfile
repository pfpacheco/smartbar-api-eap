# syntax=docker/dockerfile:1.7

# ------------------------------------------------------------------------------
# Build stage: resolve and install locked runtime dependencies only (--only main)
# ------------------------------------------------------------------------------
FROM python:3.14-slim AS build

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=true \
    POETRY_NO_INTERACTION=1

WORKDIR /app

RUN apt-get update \
    && apt-get install --no-install-recommends -y build-essential \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir poetry==2.5.4

COPY pyproject.toml poetry.lock ./

# Exclude dev/test tools and optional ml (LoRA) group from runtime API image.
RUN poetry install --only main --no-root --no-ansi

# ------------------------------------------------------------------------------
# Run stage: minimal hardened non-root runtime image
# ------------------------------------------------------------------------------
FROM python:3.14-slim AS run

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

RUN groupadd --gid 10001 smartbar \
    && useradd --uid 10001 --gid 10001 --shell /usr/sbin/nologin --create-home smartbar

COPY --from=build --chown=smartbar:smartbar /app/.venv /app/.venv
COPY --chown=smartbar:smartbar smartbar /app/smartbar
COPY --chown=smartbar:smartbar alembic /app/alembic
COPY --chown=smartbar:smartbar alembic.ini main.py /app/

USER smartbar

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=3)"

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
