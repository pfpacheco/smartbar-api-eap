# Smart Bar LLM Attendant MVP API (`smartbar-api-eap`)

FastAPI backend for the **Smart Bar LLM Attendant MVP** — combining natural-language guest menu discovery and SSE chat with deterministic backend guardrails (age verification, rolling standard-drink pacing caps, allergen recipe checks, intoxication/conduct escalation), live KDS fulfillment, POS adapter support, and full observability.

Machine-readable specification: [`.specs/spec.yml`](.specs/spec.yml) (`SPEC-YAML-SBAR-2026-001`, spec version `1.6.1`, status `draft_for_review`).  
Package version: `0.1.0` ([`pyproject.toml`](pyproject.toml)).

---

## Table of Contents

- [Overview & Architecture Principles](#overview--architecture-principles)
- [Pilot Scope & Specification Metadata](#pilot-scope--specification-metadata)
- [Repository Layout](#repository-layout)
- [Prerequisites](#prerequisites)
- [How to Run the Application](#how-to-run-the-application)
  - [Option 1: Docker Compose (Recommended Full Stack)](#option-1-docker-compose-recommended-full-stack)
  - [Option 2: Local Development (Poetry + Uvicorn)](#option-2-local-development-poetry--uvicorn)
  - [Standalone Docker Build & Run](#standalone-docker-build--run)
- [Accessing the App & Swagger / OpenAPI Docs](#accessing-the-app--swagger--openapi-docs)
- [Configuration & Environment Variables](#configuration--environment-variables)
- [API Endpoints Reference](#api-endpoints-reference)
- [Quick `curl` Walkthrough](#quick-curl-walkthrough)
- [Testing, Linting & Type Checking](#testing-linting--type-checking)
- [Specification Summary (`spec.yml`)](#specification-summary-specyml)
  - [Functional Requirements (FR-001 – FR-007)](#functional-requirements-fr-001--fr-007)
  - [LLM Tool Contracts (`llm_tools`)](#llm-tool-contracts-llm_tools)
  - [Non-Functional Requirements & SLAs](#non-functional-requirements--slas)
  - [Responsible-Service & Safety Policies](#responsible-service--safety-policies)
  - [Security Constraints](#security-constraints)
  - [Data Architecture (MySQL, Elasticsearch, Redis)](#data-architecture-mysql-elasticsearch-redis)
  - [Database Migrations (Alembic)](#database-migrations-alembic)
  - [Logging & Observability](#logging--observability)
  - [LoRA / QLoRA Fine-Tuning & Promotion Gates](#lora--qlora-fine-tuning--promotion-gates)
  - [Kubernetes & CI/CD Gates](#kubernetes--cicd-gates)
- [Known Implementation Notes](#known-implementation-notes)
- [Related Documents](#related-documents)

---

## Overview & Architecture Principles

From [`.specs/spec.yml`](.specs/spec.yml):

1. **LLM handles dialogue**: natural-language discovery, multilingual matching (`EN` / `PT` / `ES`), and flavor pairing.
2. **Deterministic backend enforces truth**: pricing, live inventory, safety gates, idempotency, and transactions live exclusively in backend services.
3. **Zero-trust LLM boundary**: model outputs can never bypass age gates, modify prices, or fabricate allergens.
4. **Graceful degradation**: falls back to a cached static digital menu within **3.0s** if the LLM/network degrades, and degrades search from Elasticsearch to MySQL if ES is unavailable.

### Core Tech Stack

| Layer | Technology |
| --- | --- |
| API / ASGI | Python `>=3.14`, FastAPI `0.170.x`, Uvicorn `0.58.x`, Pydantic Settings |
| Primary DB / ORM | MySQL `8.4` (InnoDB, `utf8mb4`), SQLAlchemy `2.1+`, Alembic, `pymysql` + `cryptography`, `aiomysql` |
| Search Index | Elasticsearch `8.19.3` in Compose / spec (see [Known Implementation Notes](#known-implementation-notes) for client pin) |
| Cache & Idempotency | Redis `7` (`allkeys-lru` cache + dedicated `noeviction` AOF idempotency instance) with in-memory fallback |
| Auth & Validation | `PyJWT` (`HS256`), RBAC, `jsonschema` strict tool validation |
| LLM Runtime | Ollama `0.40.26` (`qwen2.5:0.5b` default) via lean OpenAI-compatible HTTP client (`httpx`); swappable for vLLM/TGI/hosted ZDR API |
| Observability | `structlog` JSON logging with PII redaction, OpenTelemetry (`OTLP` gRPC exporter), in-memory metrics registry |
| ML / Fine-Tuning | `torch`, `transformers`, `peft`, `accelerate`, `bitsandbytes` (excluded from runtime Docker image) |
| Quality | `pytest`, `pytest-asyncio`, `pytest-cov`, `ruff`, `mypy` (`strict = true`) |

---

## Pilot Scope & Specification Metadata

| Field | Value |
| --- | --- |
| Spec ID | `SPEC-YAML-SBAR-2026-001` |
| Spec Version | `1.6.1` (`draft_for_review`) |
| Author | Paulo Francesco Pacheco (`pfpacheco@gmail.com`) |
| Related SoW / Spec | `SOW-SBAR-2026-001` / `SPEC-SBAR-2026-001` |
| Scope Phase | `mvp_phase_1_and_core_phase_2` |
| Pilot Bounds | `1` venue, `<= 100` menu items, `30` concurrent tables (`<= 50` guest sessions), `10` weeks |
| License | Proprietary — Internal Use Only |

### Spec Changelog Highlights

- `1.0.0` — Initial FR/NFR, security, policies, DB, logging, observability, and UML 2.5 traceability.
- `1.1.0` — Mandatory multi-stage Docker and Kubernetes deployment requirements.
- `1.2.0` — MySQL 8.4 primary DB, Elasticsearch 8.x search index, Redis 7 key-value cache.
- `1.3.0` — SQLAlchemy 2.x declarative ORM and Alembic metadata mapping.
- `1.4.0` / `1.4.1` — Automated testing/CI gates, LoRA fine-tuning spec, `PrepStation` enum, and tooling parity cleanup.
- `1.5.0` — Multi-stage [`Dockerfile`](Dockerfile) and [`compose.yml`](compose.yml) runtime topology (`api`, `migrate`, `mysql`, `redis-cache`, `redis-idempotency`, `elasticsearch`).
- `1.6.0` / `1.6.1` — Activated local OpenAI-compatible Ollama LLM runtime (`llm`, `llm-pull`) in Compose, added LLM readiness probe check, and aligned spec with `pyproject.toml`.

---

## Repository Layout

```text
smartbar-api-eap/
├── .specs/
│   └── spec.yml                 # Machine-readable technical specification (v1.6.1)
├── alembic/
│   ├── env.py                   # Wired to smartbar.models.Base.metadata & SMARTBAR_DATABASE_URL
│   └── versions/
│       └── 0001_initial_schema.py
├── docs/
│   ├── Project Specification Document — Smart Bar LLM Attendant MVP (with Full UML 2.5 Suite).docx
│   └── Statement of Work (SoW) — Smart Bar LLM Attendant MVP.docx
├── smartbar/
│   ├── main.py                  # FastAPI app factory, middleware, router wiring
│   ├── config.py                # Pydantic Settings (SMARTBAR_* env vars)
│   ├── security.py              # JWT creation/verification, RBAC Role enum, rate limiter
│   ├── logging.py               # structlog JSON logger + PII/secret redaction
│   ├── observability.py         # OpenTelemetry tracing & Prometheus-style metrics registry
│   ├── api/                     # Route modules (health, auth, menu, orders, chat, kds, analytics)
│   ├── db/                      # SQLAlchemy session manager, Redis/in-memory cache, Elasticsearch adapter
│   ├── models/                  # SQLAlchemy 2.x ORM entities & StrEnums
│   ├── schemas/                 # API DTOs & strict llm_tools JSON Schema contracts
│   └── services/                # Guardrails, menu, orders, KDS, POS connector, LLM client/orchestrator, analytics, LoRA
├── tests/
│   ├── __init__.py
│   ├── conftest.py              # SQLite in-memory fixtures & seeded catalog
│   ├── test_api.py              # End-to-end API, SSE, RBAC, and idempotency tests
│   ├── test_guardrails.py       # FR-004 deterministic safety guardrail tests
│   ├── test_llm_client.py       # OpenAI-compatible LLM streaming & static fallback tests
│   ├── test_orm_and_models.py   # ORM relationships and unique idempotency constraint tests
│   └── test_redaction_and_security.py  # Log redaction, JWT, tool schemas, delimiters, LoRA gates
├── alembic.ini
├── compose.yml                  # Full local stack (MySQL, Redis x2, Elasticsearch, Ollama LLM, migrate, api)
├── Dockerfile                   # Multi-stage build/run non-root image
├── .dockerignore
├── .env.example                 # Local Compose environment template
├── main.py                      # Thin ASGI entrypoint exporting `app` and `create_app`
├── pyproject.toml               # Poetry dependencies and pytest/ruff/mypy config
├── poetry.lock
└── test_main.http               # Sample HTTP requests file
```

---

## Prerequisites

- **For Docker Compose**: Docker Engine + Docker Compose v2 (`docker compose`).
- **For local development**: Python `>=3.14` and Poetry `2.x` (`poetry`).
  - MySQL 8.4, Redis 7, and Elasticsearch 8.19.3 are **optional** for unit tests and basic local startup because Redis and Elasticsearch default to disabled (`InMemoryCacheAdapter` + MySQL fallback), though API routes that persist data require a reachable database (MySQL via `SMARTBAR_DATABASE_URL`, or SQLite for quick smoke testing).

---

## How to Run the Application

### Option 1: Docker Compose (Recommended Full Stack)

Starts **all 8 services** defined in [`compose.yml`](compose.yml): `mysql`, `redis-cache`, `redis-idempotency`, `elasticsearch`, `llm` (Ollama `0.40.26`), one-shot `llm-pull` (`qwen2.5:0.5b`), one-shot `migrate` (`alembic upgrade head`), and hardened non-root `api`.

> If your machine provides the standalone CLI instead of the Compose plugin, use `docker-compose` in place of `docker compose`.

```bash
# 1. (Optional) Create local .env from template
cp .env.example .env

# 2. Build and start the full stack
docker compose up --build

# Or run detached
docker compose up --build -d

# Check container status and healthchecks
docker compose ps

# Follow API logs (structured JSON)
docker compose logs -f api

# Stop services (add -v to wipe database/ES/Redis volumes)
docker compose down
```

#### Exposed Local Ports (Docker Compose)

| Service | Host Port | Notes |
| --- | --- | --- |
| `api` | `http://127.0.0.1:8000` | FastAPI + Uvicorn (non-root user `smartbar`, UID `10001`, read-only rootfs, `/tmp` tmpfs) |
| `mysql` | `localhost:3306` | MySQL 8.4 (`utf8mb4` / `utf8mb4_0900_ai_ci`, user/pass/db default: `smartbar`) |
| `redis-cache` | `localhost:6379` | Redis 7 (`--maxmemory-policy allkeys-lru`) |
| `redis-idempotency` | `localhost:6380` | Redis 7 (`--appendonly yes --maxmemory-policy noeviction`) |
| `elasticsearch` | `http://localhost:9200` | Single-node ES 8.19.3 (`xpack.security.enabled=false` for local dev **only**) |
| `llm` | `http://localhost:11434` | Ollama `0.40.26` OpenAI-compatible runtime (`ollama_data` volume; `qwen2.5:0.5b` pulled by `llm-pull`) |

> **Security note**: `elasticsearch` disables TLS/API key auth only inside local dev `compose.yml`. Staging/production Kubernetes deployments must enforce TLS, API key/RBAC, and managed secrets.

### Option 2: Local Development (Poetry + Uvicorn)

```bash
# Install dependencies (note: ml group is currently non-optional in pyproject.toml)
poetry install

# Run against a local MySQL instance (after configuring .env or env vars)
poetry run alembic upgrade head
poetry run uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

If you already have `.venv` activated (as present in this repo):

```bash
source .venv/bin/activate
uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

To start only the backing infrastructure in Docker while running FastAPI locally with `--reload`:

```bash
docker compose up -d mysql redis-cache redis-idempotency elasticsearch
export SMARTBAR_REDIS_ENABLED=true
export SMARTBAR_REDIS_URL=redis://localhost:6379/0
export SMARTBAR_REDIS_IDEMPOTENCY_URL=redis://localhost:6380/0
export SMARTBAR_ELASTICSEARCH_ENABLED=true
export SMARTBAR_ELASTICSEARCH_URL=http://localhost:9200
poetry run alembic upgrade head
poetry run uvicorn main:app --reload
```

### Standalone Docker Build & Run

[`Dockerfile`](Dockerfile) uses a two-stage build (`build` -> `run`) based on `python:3.14-slim`:
- `build` stage installs locked **main** dependencies only (`poetry install --only main --no-root --no-ansi`), excluding `dev` and `ml` (LoRA) groups.
- `run` stage copies `.venv`, `smartbar/`, `alembic/`, `alembic.ini`, and `main.py`, runs as non-root `smartbar` (`10001:10001`), exposes `8000`, and defines a `HEALTHCHECK` against `/health/live`.

```bash
docker build -t smartbar-api-eap:0.1.0 .

docker run --rm -p 8000:8000 \
  --read-only --tmpfs /tmp \
  --security-opt no-new-privileges:true \
  --cap-drop ALL \
  -e SMARTBAR_JWT_SECRET_KEY="replace-with-32-byte-secret-in-secret-manager" \
  -e SMARTBAR_DATABASE_URL="mysql+pymysql://smartbar:smartbar@host.docker.internal:3306/smartbar" \
  smartbar-api-eap:0.1.0
```

---

## Accessing the App & Swagger / OpenAPI Docs

Once the server is running on port `8000` (defaults are unchanged in [`smartbar/main.py`](smartbar/main.py)):

| Resource | URL | Description |
| --- | --- | --- |
| **Root / Service Info** | `http://127.0.0.1:8000/` | Returns `{"service":"smartbar-api","version":"0.1.0","status":"ok"}` |
| **Swagger UI** | `http://127.0.0.1:8000/docs` | Interactive OpenAPI Explorer with **Authorize** bearer-token dialog |
| **ReDoc** | `http://127.0.0.1:8000/redoc` | Alternative clean API documentation view |
| **OpenAPI JSON Schema** | `http://127.0.0.1:8000/openapi.json` | Machine-readable OpenAPI 3.1 schema for client generation & contract tests |
| **Startup Probe** | `http://127.0.0.1:8000/health/startup` | App boot check |
| **Liveness Probe** | `http://127.0.0.1:8000/health/live` | Process alive check (used by Docker `HEALTHCHECK`) |
| **Readiness Probe** | `http://127.0.0.1:8000/health/ready` | Checks MySQL, Redis (`503` if either fails), Elasticsearch (`degraded_mysql_fallback` if down), and LLM (`degraded_static_fallback` if down) |
| **KDS WebSocket** | `ws://127.0.0.1:8000/ws/kds` | Real-time KDS ticket/escalation broadcast feed |

### Using Swagger UI with Authentication

1. Open `http://127.0.0.1:8000/docs`.
2. Call `POST /api/v1/auth/guest-session` (for guest endpoints) or `POST /api/v1/auth/staff-token` (with `role`: `bartender`, `venue_admin`, or `service_orchestrator`).
3. Copy the returned `access_token`.
4. Click **Authorize** (top right in Swagger UI), paste the token (without the `Bearer ` prefix — HTTPBearer adds it automatically), and click **Authorize**.
5. For `PATCH /api/v1/tabs/{tab_id}` and `POST /api/v1/orders/submit`, provide a unique string in the `Idempotency-Key` header field.

---

## Configuration & Environment Variables

All runtime settings are loaded by [`smartbar/config.py`](smartbar/config.py) (`Settings`) using prefix `SMARTBAR_` and optional `.env` file. See [`.env.example`](.env.example).

| Variable | Default | Description |
| --- | --- | --- |
| `SMARTBAR_SERVICE_NAME` | `smartbar-api` | Service name in JSON logs & OTel resource |
| `SMARTBAR_ENVIRONMENT` | `development` | Environment label |
| `SMARTBAR_LOG_LEVEL` | `INFO` | Logging verbosity |
| `SMARTBAR_JWT_SECRET_KEY` | `dev-only-change-me-in-secret-manager-32bytes` | Signing secret (`min_length=16`). **Override in prod via Secret Manager.** |
| `SMARTBAR_JWT_ALGORITHM` | `HS256` | JWT signing algorithm |
| `SMARTBAR_GUEST_SESSION_TTL_SECONDS` | `14400` | Guest JWT lifetime (4h) |
| `SMARTBAR_STAFF_TOKEN_TTL_SECONDS` | `28800` | Staff JWT lifetime (8h) |
| `SMARTBAR_CORS_ALLOWED_ORIGINS` | `["http://localhost:3000"]` | JSON array of allowed origins |
| `SMARTBAR_CHAT_RATE_LIMIT_PER_MIN` | `20` | Sliding-window limit for `POST /api/v1/chat` per session |
| `SMARTBAR_ORDER_SUBMIT_RATE_LIMIT_PER_MIN` | `6` | Sliding-window limit for `POST /api/v1/orders/submit` per table |
| `SMARTBAR_DATABASE_URL` | `mysql+pymysql://smartbar:smartbar@localhost:3306/smartbar` | SQLAlchemy connection URL (also read by Alembic) |
| `SMARTBAR_REDIS_ENABLED` | `false` (`true` in Compose) | Enable Redis adapter; falls back to `InMemoryCacheAdapter` when `false` |
| `SMARTBAR_REDIS_URL` | `redis://localhost:6379/0` | LRU cache Redis instance |
| `SMARTBAR_REDIS_IDEMPOTENCY_URL` | `redis://localhost:6379/1` (`:6380/0` in Compose) | `noeviction` AOF Redis instance for idempotency keys |
| `SMARTBAR_ELASTICSEARCH_ENABLED` | `false` (`true` in Compose) | Enable Elasticsearch search adapter; falls back to MySQL when `false`/down |
| `SMARTBAR_ELASTICSEARCH_URL` | `https://localhost:9200` (`http://elasticsearch:9200` in Compose) | Elasticsearch cluster URL |
| `SMARTBAR_ELASTICSEARCH_API_KEY` | `null` | Optional ES API key |
| `SMARTBAR_ELASTICSEARCH_MENU_INDEX` | `menu_items_v1` | Menu search index name |
| `SMARTBAR_ELASTICSEARCH_PAIRINGS_INDEX` | `flavor_pairings_v1` | Flavor pairings index name |
| `SMARTBAR_DEFAULT_PACING_WINDOW_MINUTES` | `120` | Rolling standard-drink window |
| `SMARTBAR_DEFAULT_MAX_STANDARD_DRINKS` | `3.0` | Max standard drinks per rolling window |
| `SMARTBAR_STATIC_MENU_FALLBACK_TIMEOUT_MS` | `3000` | Fallback SLA timeout (ms) |
| `SMARTBAR_MENU_SNAPSHOT_TTL_SECONDS` | `300` | Cache TTL for `menu:snapshot:v1` |
| `SMARTBAR_MENU_ITEM_CACHE_TTL_SECONDS` | `300` | Cache TTL for `menu:item:{id}` |
| `SMARTBAR_SEARCH_CACHE_TTL_SECONDS` | `60` | Cache TTL for `search:query:{hash}` |
| `SMARTBAR_IDEMPOTENCY_TTL_SECONDS` | `86400` | Idempotency key TTL (24h) |
| `SMARTBAR_POS_WEBHOOK_URL` | `null` | External POS webhook URL |
| `SMARTBAR_POS_STANDALONE_KDS_MODE` | `true` | KDS-only pilot fallback mode |
| `SMARTBAR_POS_TIMEOUT_SECONDS` | `2.0` | POS webhook timeout |
| `SMARTBAR_LLM_ENABLED` | `false` (`true` in Compose) | Enable active OpenAI-compatible HTTP LLM streaming; offline deterministic fallback when `false` |
| `SMARTBAR_LLM_BASE_URL` | `http://localhost:11434/v1` (`http://llm:11434/v1` in Compose) | OpenAI-compatible `/v1` base URL (Ollama, vLLM, TGI, or hosted ZDR API) |
| `SMARTBAR_LLM_API_KEY` | `null` | Optional bearer API key for hosted ZDR LLM providers |
| `SMARTBAR_LLM_MODEL_ID` | `qwen2.5:0.5b` | Configured model identifier (also pulled by `llm-pull` in Compose) |
| `SMARTBAR_LLM_LORA_ADAPTER_PATH` | `null` | Optional LoRA adapter path |
| `SMARTBAR_LLM_TIMEOUT_SECONDS` | `3.0` (`15.0` in Compose) | LLM call timeout before static menu fallback (`15.0` allows local CPU cold start) |
| `SMARTBAR_LLM_ZERO_DATA_RETENTION` | `true` | ZDR policy flag |
| `SMARTBAR_OTLP_ENDPOINT` | `null` | Optional OTLP gRPC collector endpoint |
| `SMARTBAR_OTEL_NORMAL_SAMPLE_RATE` | `0.20` | OTel trace sampling ratio |

Docker Compose also accepts `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD`, and `MYSQL_ROOT_PASSWORD` (see [`.env.example`](.env.example)).

---

## API Endpoints Reference

| Tag | Method | Path | Auth / Roles | Special Headers / Notes |
| --- | --- | --- | --- | --- |
| `meta` | `GET` | `/` | Public | Service name, version, status |
| `health` | `GET` | `/health/startup` | Public | Startup probe |
| `health` | `GET` | `/health/live` | Public | Liveness probe |
| `health` | `GET` | `/health/ready` | Public | MySQL, Redis, ES check (`503` if MySQL/Redis down) |
| `auth` | `POST` | `/api/v1/auth/guest-session` | Public | Creates `Tab` + `Session`, returns `201` with guest JWT |
| `auth` | `POST` | `/api/v1/auth/staff-token` | Public (MVP) | Issues JWT for `bartender`, `venue_admin`, or `service_orchestrator` |
| `menu` | `GET` | `/api/v1/menu` | Any valid role | `query`, `tags[]`, `max_abv`, `exclude_allergens[]` (in-stock only) |
| `menu` | `GET` | `/api/v1/menu/static` | Public | Cached static digital menu snapshot (fallback) |
| `menu` | `POST` | `/api/v1/recommend` | Any valid role | `flavor_notes`, `base_spirit`, `price_tier`, `exclude_allergens` |
| `menu` | `PATCH` | `/api/v1/menu/{menu_item_id}/stock` | `bartender`, `venue_admin` | Toggle live `in_stock` flag |
| `orders` | `POST` | `/api/v1/orders/validate` | Any valid role | Deterministic FR-004 guardrail check & price recomputation |
| `orders` | `PATCH` | `/api/v1/tabs/{tab_id}` | Any valid role | **Requires `Idempotency-Key` header** (`add` / `remove` / `replace`) |
| `orders` | `POST` | `/api/v1/orders/submit` | Any valid role | **Requires `Idempotency-Key` header**; rate-limited `6/min/table`; hard safety gate |
| `orders` | `POST` | `/api/v1/escalations` | `service_orchestrator`, `venue_admin` | Creates escalation ticket (`201`) & pauses AI on session |
| `chat` | `POST` | `/api/v1/chat` | `guest`, `service_orchestrator` | SSE stream (`text/event-stream`); rate-limited `20/min/session`; supports `simulate_llm_timeout` |
| `kds` | `GET` | `/api/v1/kds/tickets` | `bartender`, `venue_admin` | Tickets grouped by `DRAFT`, `COCKTAIL`, `MOCKTAIL`, `KITCHEN` |
| `kds` | `GET` | `/api/v1/kds/escalations` | `bartender`, `venue_admin` | Lists escalation tickets newest-first |
| `kds` | `POST` | `/api/v1/kds/escalations/{ticket_id}/claim` | `bartender`, `venue_admin` | One-tap claim (`staff_id`) |
| `kds` | `PATCH` | `/api/v1/kds/sessions/{session_id}/ai-pause` | `bartender`, `venue_admin` | Pause/resume AI on a table session |
| `kds` | `PATCH` | `/api/v1/kds/tabs/{tab_id}/verify-age` | `bartender`, `venue_admin` | Mark `guest_verified_age` after physical ID check |
| `kds` | `POST` | `/api/v1/kds/tabs/{tab_id}/override` | `bartender`, `venue_admin` | Records audited `STAFF_POLICY_OVERRIDE` |
| `kds` | `WS` | `/ws/kds` | WebSocket | Live KDS broadcast stream |
| `analytics` | `GET` | `/api/v1/analytics/summary` | `venue_admin`, `bartender` | Anonymized order volume, escalation rate, fallbacks, p50/p95 TTFT, pairings |

> **CORS**: Allows `GET`, `POST`, `PATCH`, `OPTIONS` and headers `Authorization`, `Content-Type`, `Idempotency-Key`.  
> **Response headers**: Middleware sets `Strict-Transport-Security: max-age=63072000; includeSubDomains` and `X-Content-Type-Options: nosniff`.

---

## Quick `curl` Walkthrough

```bash
BASE="http://127.0.0.1:8000"

# 1. Readiness probe
curl -s "$BASE/health/ready" | jq

# 2. Static digital menu fallback (no auth)
curl -s "$BASE/api/v1/menu/static" | jq

# 3. Create a guest QR session for table T-12
GUEST_JSON=$(curl -s -X POST "$BASE/api/v1/auth/guest-session" \
  -H "Content-Type: application/json" \
  -d '{"table_id":"T-12","channel":"QR_WEB","language":"en"}')
GUEST_TOKEN=$(echo "$GUEST_JSON" | jq -r .access_token)
TAB_ID=$(echo "$GUEST_JSON" | jq -r .tab_id)

# 4. Search menu excluding peanuts
curl -s "$BASE/api/v1/menu?exclude_allergens[]=PEANUTS" \
  -H "Authorization: Bearer $GUEST_TOKEN" | jq

# 5. Stream chat (SSE)
curl -N -X POST "$BASE/api/v1/chat" \
  -H "Authorization: Bearer $GUEST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"message":"I want something citrus and non-alcoholic"}'

# 6. Simulate LLM timeout -> static_menu_fallback SSE event
curl -N -X POST "$BASE/api/v1/chat" \
  -H "Authorization: Bearer $GUEST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"message":"hello","simulate_llm_timeout":true}'

# 7. Issue bartender token & verify guest age
STAFF_TOKEN=$(curl -s -X POST "$BASE/api/v1/auth/staff-token" \
  -H "Content-Type: application/json" \
  -d '{"staff_id":"bartender-ana","role":"bartender"}' | jq -r .access_token)

curl -s -X PATCH "$BASE/api/v1/kds/tabs/$TAB_ID/verify-age" \
  -H "Authorization: Bearer $STAFF_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"guest_verified_age":true}' | jq

# 8. Submit order idempotently (replace <MENU_ITEM_ID>)
curl -s -X POST "$BASE/api/v1/orders/submit" \
  -H "Authorization: Bearer $GUEST_TOKEN" \
  -H "Idempotency-Key: demo-order-001" \
  -H "Content-Type: application/json" \
  -d "{\"tab_id\":\"$TAB_ID\",\"priority\":\"normal\",\"items\":[{\"menu_item_id\":\"<MENU_ITEM_ID>\",\"quantity\":1}]}" | jq

# 9. View KDS tickets grouped by prep station & analytics summary
curl -s "$BASE/api/v1/kds/tickets" -H "Authorization: Bearer $STAFF_TOKEN" | jq
curl -s "$BASE/api/v1/analytics/summary" -H "Authorization: Bearer $STAFF_TOKEN" | jq
```

---

## Testing, Linting & Type Checking

All test commands use the isolated in-memory SQLite + `InMemoryCacheAdapter` fixtures in [`tests/conftest.py`](tests/conftest.py), so they run with **no external database or Docker stack required**.

```bash
# Run full test suite (with coverage report)
poetry run pytest --cov=smartbar --cov-report=term-missing

# Run individual test modules
poetry run pytest tests/test_api.py
poetry run pytest tests/test_guardrails.py
poetry run pytest tests/test_llm_client.py
poetry run pytest tests/test_orm_and_models.py
poetry run pytest tests/test_redaction_and_security.py

# Lint and format checks (ruff, target Python 3.14, line-length 100)
poetry run ruff check smartbar tests
poetry run ruff format --check smartbar tests

# Strict static type checking (mypy strict = true)
poetry run mypy smartbar tests
```

(If using the local venv directly, omit `poetry run` after `source .venv/bin/activate`.)

### Test Suite Coverage

| File | What it tests |
| --- | --- |
| [`tests/test_api.py`](tests/test_api.py) | Health probes, menu allergen/stock filtering, full order lifecycle with age gate & idempotency replay, SSE chat & static fallback, RBAC enforcement |
| [`tests/test_guardrails.py`](tests/test_guardrails.py) | FR-004 age gate, non-alcoholic bypass, allergen conflicts, missing recipe escalation, rolling pacing cap, intoxication/prompt-injection signals, out-of-stock rejection |
| [`tests/test_llm_client.py`](tests/test_llm_client.py) | OpenAI-compatible LLM SSE token streaming with `<guest_input>` delimiting and timeout fallback to `static_menu_fallback` |
| [`tests/test_orm_and_models.py`](tests/test_orm_and_models.py) | SQLAlchemy 2.x ORM relationships and `OrderLineItem.idempotency_key` uniqueness (`IntegrityError`) |
| [`tests/test_redaction_and_security.py`](tests/test_redaction_and_security.py) | Log PII/Bearer redaction, JWT round-trip, strict `llm_tools` JSON Schema validation, `<guest_input>` delimiting, LoRA promotion-gate checks |

Target coverage from `spec.yml`: **80%** overall (**100%** branch coverage target on the FR-004 guardrail engine).

---

## Specification Summary (`spec.yml`)

### Functional Requirements (FR-001 – FR-007)

| ID | Name | Milestone | Priority | Summary |
| --- | --- | --- | --- | --- |
| `FR-001` | Guest QR Mobile Web Chat | M4 | `must_have` | Responsive PWA from table QR; language detection, ABV/allergen readout, `<= 3.0s` static menu fallback |
| `FR-002` | LLM Orchestrator & Tool Router | M3 | `must_have` | SSE streaming, strict JSON Schema tool validation, rejects ungrounded price/stock/allergen claims |
| `FR-003` | Menu, Recipe & Live Inventory Service | M2 | `must_have` | Authoritative catalog, explicit ingredients & allergens, live stock toggles |
| `FR-004` | Policy, Safety & Responsible Service Guardrail Engine | M3 | `must_have` | Hard gates: age verification, rolling standard-drink cap, DB allergen cross-check, silent intoxication escalation |
| `FR-005` | KDS & Staff Escalation Console | M4 | `must_have` | Bartender tablet UI grouped by `prep_station`, 1-sentence AI summary, one-tap claim, AI pause/resume, overrides |
| `FR-006` | POS / Tab Integration Connector | M4 | `must_have` | Idempotent POS adapter with standalone KDS-only pilot fallback mode |
| `FR-007` | Operational Analytics & Reporting | M5 | `should_have` | Anonymized volume, escalation rate, fallback count, p50/p95 latency, popular pairings (no raw PII) |

### LLM Tool Contracts (`llm_tools`)

Defined in [`.specs/spec.yml`](.specs/spec.yml) and strictly validated via [`smartbar/schemas/tools.py`](smartbar/schemas/tools.py) (`extra="forbid"` + `jsonschema`):

| Tool | Stereotype | Method & Path | Auth | Latency / Constraints |
| --- | --- | --- | --- | --- |
| `search_menu` | `LLMTool` | `GET /api/v1/menu` | `session_jwt` | Read-only, `<= 250ms` |
| `get_recommendation` | `LLMTool` | `POST /api/v1/recommend` | `session_jwt` | Read-only, `<= 350ms`, `in_stock == true` only |
| `validate_order` | `SafetyGate` | `POST /api/v1/orders/validate` | `session_jwt` | Hard block, escalate on fail, full audit |
| `update_tab` | `IdempotentEndpoint` | `PATCH /api/v1/tabs/{tab_id}` | `session_jwt` | `Idempotency-Key` header, TTL `86400s` |
| `submit_to_bar` | `SafetyGate_And_IdempotentEndpoint` | `POST /api/v1/orders/submit` | `session_jwt` | Hard block, `Idempotency-Key` header, TTL `86400s` |
| `escalate_to_staff` | `SafetyGate` | `POST /api/v1/escalations` | `service_token` | Pauses AI on table, notifies KDS, full audit |

### Non-Functional Requirements & SLAs

- **Performance**: Chat TTFT `p50 <= 1500ms`, `p95 <= 2500ms`; voice E2E target `2000ms` (post-MVP Phase 3); tool execution `p95 <= 400ms`; KDS push `p95 <= 500ms`; static menu fallback `<= 3000ms`; `50` concurrent pilot sessions.
- **Reliability**: `99.5%` availability, `100%` deduplication on `update_tab` / `submit_to_bar` retries, RPO `15 min`, RTO `60 min`.
- **Quality & Accuracy**: Tool-calling accuracy `>= 98.0%`, unverified allergen claims `0`, safety-gate block rate `100.0%`.
- **Compatibility**: Latest 2 major versions of iOS Safari, Android Chrome, Desktop Chrome/Edge; KDS tablet landscape `>= 1024x768`.

### Responsible-Service & Safety Policies

- **Age Verification**: Hard backend gate for any item with `abv > 0`. Unverified attempts block `submit_to_bar` and trigger silent `escalate_to_staff`.
- **Responsible Alcohol Pacing**: Rolling window (`120 min` default), max `3.0` standard drinks (configurable via `policy_rules` / env). Exceeding blocks automated order and routes to bartender review.
- **Allergen Safety**: Source of truth is strictly MySQL `ingredients` + `menu_item_ingredients` (`llm_memory_fallback: prohibited`). Missing recipe data refuses automated confirmation and escalates.
- **Intoxication & Conduct Escalation**: Slurred/incoherent text, hostile/abusive language, or repeated bypass attempts trigger silent escalation with a 1-sentence AI summary (never argues with guest).
- **Data Privacy & Retention**: No raw voice recordings or government ID images stored. Guest chat transcripts anonymized after `7` days; escalated safety audits `90` days; anonymized analytics `365` days; AES-256 at rest.

### Security Constraints

- **Transport**: TLS 1.3, HSTS enabled, mTLS or private VPC for internal service calls.
- **Roles (RBAC)**: `guest`, `bartender`, `venue_admin`, `service_orchestrator`.
- **Rate Limits**: Chat `20 req/min/session`; Order submit `6 req/min/table`.
- **LLM Security**: `<guest_input>` untrusted delimiters, tool output sanitization, backend recomputation of all prices/totals, hard independent state checks, Zero Data Retention (ZDR) on external LLM APIs.
- **Secrets**: Managed Cloud Secret Manager (90-day rotation); never committed to Git or container images.

### Data Architecture (MySQL, Elasticsearch, Redis)

#### Primary Relational Database — MySQL 8.4 / SQLAlchemy 2.x (`smartbar/models/entities.py`)

| Table | ORM Model | PK | Key Columns / Enums / Constraints |
| --- | --- | --- | --- |
| `menu_items` | `MenuItem` | `id` (UUID) | `prep_station`: `DRAFT`, `COCKTAIL`, `MOCKTAIL`, `KITCHEN`; indexes `idx_menu_in_stock`, `idx_menu_flavor_tags_mv` (MySQL multi-valued JSON index) |
| `ingredients` | `Ingredient` | `id` (UUID) | `name` (unique), `allergen_code` (`idx_ingredients_allergen_code`), `unit_cost` |
| `menu_item_ingredients` | `MenuItemIngredient` | `(menu_item_id, ingredient_id)` | `quantity_ml`; FKs to `menu_items.id` & `ingredients.id` |
| `tabs` | `Tab` | `tab_id` (UUID) | `status`: `OPEN`, `VALIDATING`, `PREPARING`, `SERVED`, `ESCALATED`, `CLOSED`; `idx_tabs_table_status` |
| `order_line_items` | `OrderLineItem` | `line_id` (UUID) | `UNIQUE (idempotency_key)` (`uq_order_line_idempotency_key`) |
| `sessions` | `Session` | `session_id` (UUID) | `channel`: `QR_WEB`, `VOICE_KIOSK`; `escalation_flag`, `ai_paused` |
| `policy_rules` | `PolicyRule` | `rule_id` (`VARCHAR(64)`) | `rule_type`, `threshold`, `window_minutes`, `active` |
| `escalation_tickets` | `EscalationTicket` | `ticket_id` (UUID) | `reason`, `ai_summary`, `claimed_by`, `resolved_at` |
| `audit_events` | `AuditEvent` | `event_id` (UUID) | Append-only (90-day retention), `payload_redacted` (JSON) |

#### Elasticsearch Search Indices (Discovery Only — Eventual Consistency)

- `menu_items_v1` — full-text/fuzzy discovery, flavor tags, ABV bounds, allergen pre-filtering (`refresh_interval: 1s`).
- `flavor_pairings_v1` — pre-indexed flavor profile and pairing metadata for `get_recommendation`.
- `validate_order` and `submit_to_bar` **always** re-verify live pricing, stock, and recipe allergens directly in MySQL.

#### Redis 7 Keyspaces

| Key Prefix | Purpose | TTL | Policy |
| --- | --- | --- | --- |
| `session:{session_id}` | Active dialogue window & language state | `14400s` (4h) | `allkeys-lru` |
| `idemp:{idempotency_key}` | Order/tab mutation deduplication | `86400s` (24h) | `noeviction` (dedicated instance/DB) |
| `ratelimit:{scope}:{id}` | Sliding-window rate limiting | `60s` | `allkeys-lru` |
| `menu:snapshot:v1` | Cached static digital menu for `<= 3.0s` fallback | `300s` | `allkeys-lru` |
| `menu:item:{menu_item_id}` | Hot menu item read-through cache | `300s` | `allkeys-lru` |
| `search:query:{hash}` | Repeated search/filter response cache | `60s` | `allkeys-lru` |

### Database Migrations (Alembic)

Alembic reads `target_metadata = Base.metadata` and `SMARTBAR_DATABASE_URL` dynamically via [`alembic/env.py`](alembic/env.py):

```bash
# Apply migrations
poetry run alembic upgrade head

# Roll back one revision
poetry run alembic downgrade -1

# Generate a new migration after editing smartbar/models/entities.py
poetry run alembic revision --autogenerate -m "describe_change"
```

### Logging & Observability

- **Structured JSON logs** ([`smartbar/logging.py`](smartbar/logging.py)) emit: `timestamp_utc`, `severity`, `service_name`, `trace_id`, `span_id`, `session_id`, `table_id`, `event_type`, `latency_ms`.
- **Automatic redaction**: strips `authorization`, cookies, secrets, names, emails, phone numbers, card numbers, Bearer tokens, and replaces `raw_chat_text` with `token_count` and `intent_label`.
- **Audit event types**: `AGE_VERIFICATION_CONFIRMED`, `AGE_GATE_BLOCKED`, `PACING_CAP_TRIGGERED`, `ALLERGEN_FILTER_APPLIED`, `ORDER_SUBMITTED`, `ORDER_IDEMPOTENCY_REPLAY`, `ESCALATION_CREATED`, `ESCALATION_CLAIMED`, `STAFF_AI_PAUSE_TOGGLED`, `STAFF_POLICY_OVERRIDE`, `STATIC_FALLBACK_ACTIVATED`.
- **OpenTelemetry spans** ([`smartbar/observability.py`](smartbar/observability.py)): `guest_http_request`, `llm_inference`, `tool_execution`, `guardrail_evaluation`, `pos_webhook_call`, `kds_ws_broadcast` (`20%` normal sampling; spec specifies `100%` for errors/escalations).
- **Metrics**: `smartbar_chat_ttft_ms`, `smartbar_tool_call_total`, `smartbar_guardrail_blocks_total`, `smartbar_escalations_total`, `smartbar_static_fallback_total`, `smartbar_idempotency_replays_total`, `smartbar_pos_webhook_latency_ms`, `smartbar_active_sessions`.
- **Alerts**:
  - `ALT-001` (warning): `p95(smartbar_chat_ttft_ms) > 2500` for 5m
  - `ALT-002` (critical): `increase(smartbar_static_fallback_total[5m]) > 5`
  - `ALT-003` (critical): `pos_webhook_error_rate > 5%` for 3m -> standalone KDS mode
  - `ALT-004` (high): `unclaimed_escalation_age_seconds > 120` -> flash/chime KDS
  - `ALT-005` (critical): `guardrail_service_error_count > 0` -> fail closed
- **Retention**: Operational logs `30` days, error logs `60` days, security/safety audit logs `90` days.

### LoRA / QLoRA Fine-Tuning & Promotion Gates

Defined in [`smartbar/services/lora.py`](smartbar/services/lora.py) (free of heavy ML imports so API pods stay lean).

- **Defaults**: `rank_r=16`, `lora_alpha=32`, `lora_dropout=0.05`, `bf16` (optional QLoRA 4-bit NF4), target modules `q_proj`, `k_proj`, `v_proj`, `o_proj`, `gate_proj`, `up_proj`, `down_proj`.
- **Mandatory promotion gates** (`LoRAManifest.passes_promotion_gates()`):
  - `tool_calling_accuracy_pct >= 98.0`
  - `allergen_unverified_claims == 0`
  - `safety_gate_block_rate_pct == 100.0`
  - Pinned `base_model_digest`, `adapter_sha256`, and `dataset_hash`
- Rollout: shadow evaluation -> canary traffic slice -> full promotion with automated rollback on `ALT-001` / `ALT-002` / `ALT-005`.

### Kubernetes & CI/CD Gates

Target production topology from `spec.yml`:
- **Workloads**: `smartbar-api` (`Deployment`, HPA + PDB), `db-migrations` (`Job`), `es-index-sync` (`Deployment`/`Job`).
- **Hardening**: non-root, `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`, drop `ALL` capabilities, dedicated `ServiceAccount`, `NetworkPolicy`, External Secrets Operator.
- **CI/CD gates**:
  - *PR*: unit, contract, security/policy tests, Alembic consistency, LLM eval harness.
  - *Merge to main*: full integration suite (MySQL 8.4, ES 8.x, Redis 7), multi-stage Docker build, image vulnerability scan, staging smoke tests.
  - *Pre-release / model rollout*: load/resilience benchmarks (50 sessions), red-team suite, LoRA promotion gates.

---

## Known Implementation Notes

1. **Elasticsearch client vs. server version**: [`pyproject.toml`](pyproject.toml) pins `elasticsearch == 9.6.2`, whereas [`compose.yml`](compose.yml) runs `elasticsearch:8.19.3`. The `9.6.2` client sends `compatible-with=9` headers rejected with HTTP `400` by ES `8.19.3`, so `/health/ready` reports `degraded_mysql_fallback` and search gracefully falls back to MySQL until major versions are aligned.
2. **ML dependency group**: `tool.poetry.group.ml` currently sets `optional = false` in [`pyproject.toml`](pyproject.toml), so local `poetry install` installs PyTorch/Transformers/PEFT/bitsandbytes. The Docker runtime image avoids these by using `poetry install --only main`.
3. **MVP auth endpoint**: `POST /api/v1/auth/staff-token` currently mints staff/orchestrator JWTs directly without password/OIDC verification. Production deployments must replace this with OAuth2/OIDC SSO or venue PIN verification as specified in `spec.yml`.
4. **Template HTTP request**: [`test_main.http`](test_main.http) still contains a starter `GET /hello/User` entry that is not implemented; use Swagger UI (`/docs`) or the `curl` examples above.
5. **Local defaults**: `SMARTBAR_REDIS_ENABLED`, `SMARTBAR_ELASTICSEARCH_ENABLED`, and `SMARTBAR_LLM_ENABLED` default to `false` outside Compose (falling back to `InMemoryCacheAdapter`, MySQL queries, and offline grounded responses).

---

## Related Documents

- Technical Specification (YAML): [`.specs/spec.yml`](.specs/spec.yml)
- Project Specification Document (UML 2.5): [`docs/Project Specification Document — Smart Bar LLM Attendant MVP (with Full UML 2.5 Suite).docx`](docs/Project%20Specification%20Document%20%E2%80%94%20Smart%20Bar%20LLM%20Attendant%20MVP%20%28with%20Full%20UML%202.5%20Suite%29.docx)
- Statement of Work (SoW): [`docs/Statement of Work (SoW) — Smart Bar LLM Attendant MVP.docx`](docs/Statement%20of%20Work%20%28SoW%29%20%E2%80%94%20Smart%20Bar%20LLM%20Attendant%20MVP.docx)
- Container Build & Stack: [`Dockerfile`](Dockerfile), [`compose.yml`](compose.yml), [`.env.example`](.env.example)
