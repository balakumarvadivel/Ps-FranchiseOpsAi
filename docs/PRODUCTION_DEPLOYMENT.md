# FranchiseOps AI — Production Deployment, Recovery & Operations Guide

> **Deployment-agnostic guide** for the existing FastAPI 0.115 + SQLAlchemy 2.0 + PostgreSQL + React 18 / Vite 5 architecture.

## 1. Reference Production Topology

```
HTTPS Client (Browser)
  └── TLS Reverse Proxy / CDN (Caddy / Nginx / Cloud LB)
        ├── Static SPA (React/Vite `dist/`, security headers from `vercel.json` / proxy)
        ├── `/api/v1/*` HTTP Proxy (X-Forwarded-For, X-Request-ID, graceful timeout >= 60s)
        └── `/api/v1/ws/live` WebSocket Proxy (`Upgrade`, `Connection: upgrade`, read timeout >= 3600s)
              └── FastAPI / Uvicorn API Worker(s) (`SCHEDULER_ENABLED=false` on extra replicas)
                    ├── PostgreSQL 18+ (managed or dedicated host, TLS required, WAL archiving)
                    ├── Dedicated Scheduler Process (`SCHEDULER_ENABLED=true`, advisory-lock guarded)
                    └── Redis 7+ (REQUIRED when running >1 API worker; `REALTIME_BROKER_MODE=redis`)
```

## 2. Environment Variables (Non-Secret Template)

See [backend/.env.example](../backend/.env.example). Mandatory production settings:

| Variable | Requirement |
|---|---|
| `ENV` | `production` (enables strict `SECRET_KEY` check, HSTS, disables raw reset-token responses) |
| `SECRET_KEY` | Cryptographically random string, `>= 32` characters |
| `DATABASE_URL` | PostgreSQL TLS DSN (`sslmode=require` recommended) |
| `FRONTEND_ORIGINS` | Exact HTTPS origin JSON array (never `*` with credentials) |
| `REALTIME_BROKER_MODE` | `memory` (single worker only) or `redis` (required for `>1` API workers, requires `pip install redis>=5.0.0`) |
| `REDIS_URL` | Required when `REALTIME_BROKER_MODE=redis` |
| `SCHEDULER_ENABLED` | `true` on one designated process/worker; `false` on additional API replicas |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | Default `10` / `20`; size so `replicas * (pool_size + max_overflow) < pg max_connections` |
| `SMTP_*` | Configure real SMTP before exposing password reset in production |
| `LOG_FORMAT` | `json` for structured log aggregation |

## 3. Database Migration Strategy

All Phase 2–4.4 migrations are **additive and idempotent**. Apply in order inside a controlled release step:

1. Take a pre-migration backup (`pg_dump -Fc`).
2. Apply base schema on new empty DBs (`database/schema.sql`), or additive migration scripts on existing DBs:
   - `database/migrations/phase4_2_workflow_engine.sql`
   - `database/migrations/phase4_3_approval_engine.sql`
   - `database/migrations/phase4_4_action_engine.sql`
3. Verify schema/ORM parity before shifting traffic.
4. Keep migrations backward-compatible with the prior release during rolling deploys (add nullable columns/tables first; defer destructive drops).

## 4. Backup & Restore Procedure (PostgreSQL)

### Backup (Custom Compressed Format)
```bash
pg_dump -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" \
  -Fc --no-owner --no-acl -f "franchiseops_$(date -u +%Y%m%dT%H%M%SZ).dump"
```

### Restore into a Clean Target Database
```bash
createdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" "$TARGET_DB"
pg_restore -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$TARGET_DB" \
  --no-owner --no-acl --exit-on-error "franchiseops_<timestamp>.dump"
```

### Recommended Targets & Controls
- **Encryption:** Encrypt backup artifacts at rest (AES-256 / KMS) and in transit (TLS).
- **Retention:** Daily backups for 14 days, weekly for 8 weeks, monthly for 12 months.
- **RPO:** `<= 15 minutes` (requires continuous WAL archiving / PITR); `<= 24 hours` with daily `pg_dump` only.
- **RTO:** `<= 30 minutes` for single-DB restore drill (target verified in isolated PG 18.4 drill — see Phase 4.6 report).
- **PITR:** Enable `archive_mode = on`, `wal_level = replica`, and store WAL segments off-host for point-in-time recovery.

## 5. Deployment Steps & Smoke Tests

1. Provision PostgreSQL (+ Redis if multi-worker).
2. Configure secrets via your platform secret manager (never commit `.env`).
3. Take pre-deploy backup & run idempotent migrations.
4. Build & start backend container (`backend/Dockerfile`, non-root `appuser`, `--timeout-graceful-shutdown 30`).
5. Build frontend (`npm ci && npm run build`) and serve `dist/` behind HTTPS with SPA fallback and security headers (`frontend/vercel.json` or reverse proxy).
6. Smoke test:
   - `GET /health` → `200 {"status":"healthy"}`
   - `GET /ready` → `200 {"status":"ready","database":{"connected":true},...}`
   - Confirm response headers include `X-Request-ID`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`.
   - Login, confirm `WS: connected`, verify `/app/recommendations`, `/app/workflows`, `/app/approvals`, `/app/actions`, `/app/audit-trail`.

## 6. Rollback Procedure

1. Shift traffic back to previous backend image / frontend bundle.
2. Keep additive DB tables intact (do **not** run destructive drops during incident rollback).
3. If data corruption occurred, restore the pre-migration `pg_dump` snapshot into a fresh DB, validate row counts, and repoint `DATABASE_URL`.
4. Verify `/ready` and WebSocket reconnect post-rollback.

## 7. Alert Thresholds & Troubleshooting

| Signal | Recommended Alert | Action |
|---|---|---|
| `GET /ready` != `200` | Immediate (page) | Inspect DB connectivity, pool exhaustion, or lock contention |
| HTTP 5xx rate | `> 1%` for 5 min | Correlate via `X-Request-ID` in structured backend logs |
| `scheduler.jobs.*.failures` incrementing | `>= 2` consecutive | Check advisory lock holder & DB error logs |
| Action `manual_intervention_required=true` | Immediate (ticket/alert) | Inspect Action Center detail + target row before retrying |
| Approval SLA overdue | Every 15 min | Confirm `approval_sla_scan` job ran and `last_status=succeeded` |
| WS `4429` rejections | Spike | Verify per-user connection limits & frontend disconnect cleanup |

## 8. Verification Status Matrix (Phase 4.6.3)

### Verified Locally on Isolated Host Infrastructure
- **Single-worker FastAPI + PostgreSQL 18.4** (`REALTIME_BROKER_MODE=memory`, `SCHEDULER_ENABLED=true`):
  - Fresh SQLite suite: **`144 passed, 1 skipped, 22 warnings`** (`67.49s`, `exit 0`).
  - Fresh PostgreSQL 18.4 suite (`127.0.0.1:5453`): **`144 passed, 1 skipped, 1 warning`** (`163.38s`, `PG_PYTEST_EXIT: 0`).
  - The 1 skipped test in both suites is `test_redis_multiprocess.py` (requires live `REDIS_URL`).
- **Bandit SAST (`12,840` LOC, `0` `#nosec`, `0` skipped):** **`0 High, 0 Medium, 1 Low`** (replaced 3 `B110` `pass` handlers in `realtime.py` with `logger.debug`; only intentional `B105` sentinel placeholder `DEFAULT_INSECURE_SECRET` in `config.py:5` remains).
- **Frontend Security & Regression:** `axios@1.23.0` + `follow-redirects@1.16.3` patched; `npm audit --omit=dev` retains `2` advisories (`1 high, 1 moderate`) strictly on `react-router-dom@6.30.6` (`RRD_SSR_OR_DATA_API_HITS: 0`). Fresh ESLint (`0` errors), Vite build (`2892` modules, `8.64s`), and Playwright E2E (`10/10`, `P463_E2E_EXIT: 0`, `0` console/page/HTTP errors) all passed.
- **Two-process PostgreSQL 18.4 Scheduler Locking (Phase 4.6.2):** `TWO_PROC_EXCLUSION: PASS` and `CRASH_LOCK_RECOVERY: PASS`.
- **Backup & Restore (Phase 4.6):** `pg_dump -Fc` (`195,518B`, `368ms`) → `pg_restore --exit-on-error` (`49/49` tables, `1,197ms`).

### Triggering First Remote GitHub Actions CI Run (Requires Authorization)
`.github/workflows/ci.yml` is currently **untracked locally** and has **not** executed on GitHub Actions yet. Once authorized to commit and push:
```bash
git status
git add .github/workflows/ci.yml backend frontend database docs PHASE_4_6_3_FINAL_VERIFICATION_REPORT.md
git commit -m "chore: add CI pipeline and Phase 4.6.3 hardening"
git push origin main
```
This will trigger all 6 jobs: `frontend`, `backend-security` (`bandit` + `pip-audit`), `backend-sqlite`, `backend-postgres-redis` (`postgres:18` + `redis:7-alpine`), `docker-verify`, and `playwright-e2e`.

### Blocked / Unverified Locally
- **GitHub Actions CI run:** NOT YET EXECUTED (workflow file untracked locally; awaiting push authorization).
- **Multi-worker `REALTIME_BROKER_MODE=redis`:** BLOCKED locally (`redis-server` not installed on Windows or WSL 2 Ubuntu). **Do NOT deploy `>1` API workers** until `backend-postgres-redis` passes in GitHub Actions or staging.
- **Docker image build & runtime test:** BLOCKED locally (`docker` not installed on Windows or WSL 2 Ubuntu). Configured in CI `docker-verify`.
- **`pip-audit` CVE scan:** BLOCKED locally (`api.osv.dev` TLS timeout / PyPI advisory feed stall). Configured in CI `backend-security`.

## 9. Phase 4.7 — External Integration & Connector Foundation

- **Database Migration:** Apply `database/migrations/phase4_7_integrations.sql` (additive and idempotent; creates 8 tables for connectors, indirect credential refs, config versions, health checks, sync runs, checkpoints, webhook events, and delivery attempts). Total schema tables: `57`. Rollback/re-upgrade verified on isolated PG 18.4 (`49` → `57` tables, `16` FKs, `24` indexes, `5` unique constraints, `SCHEMA_ORM_GAPS=NONE`).
- **Credential Management:** Connectors store **only** UPPER_SNAKE_CASE environment variable reference names (`provider_kind="env"`). Inject actual vendor secrets (e.g., `POS_OUTLET1_TOKEN`, `POS_OUTLET1_WEBHOOK_SECRET`) via your secret manager / container environment at runtime. Never put plaintext secrets in `config_json`.
- **SSRF & Webhook Controls:** Outbound REST calls enforce HTTPS-only, host allowlisting, DNS IP screening (blocking loopback, private, link-local, IPv4-mapped IPv6, and cloud metadata IPs), and per-hop redirect revalidation. Pair with egress firewall rules blocking RFC1918/metadata CIDR ranges to mitigate DNS rebinding TOCTOU. Inbound webhooks (`POST /api/v1/integrations/webhooks/{connector_id}/events`) require HMAC-SHA256 signature verification, `±300s` timestamp freshness, `256 KB` payload cap, and signed-body replay protection.
- **Unconnected External Vendors:** `pos_inventory_base`, `hr_workforce_base`, and unconfigured `smtp_email` remain honestly reported as `not_configured` / `vendor_not_connected` until real vendor endpoints and credentials are supplied.
- **Phase 4.6.3 Gate Preserved:** Remote GitHub Actions CI (`ci/phase-4-6-3-verification` PR), live Redis multi-worker fan-out, Docker runtime smoke test, and `pip-audit` remain **CONDITIONAL GO / pending remote execution** — Phase 4.7 does not replace those checks.
