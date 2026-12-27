# FranchiseOps AI — Module 7.9: Docker & Redis 7 Verification Report

**Date:** 2026-12-27  
**Environment:** Windows local host (`d:\programs\psFranchiseOpsAi-module7`)

---

## 1. Fresh Host Tool Discovery (Executed 2026-12-27)

| Tool / Runtime | Fresh Check Result |
| --- | --- |
| `docker` | `NOT_FOUND` |
| `Docker Desktop` (`C:\Program Files\Docker\Docker\Docker Desktop.exe`) | `False` |
| `podman` | `NOT_FOUND` |
| `redis-server` | `NOT_FOUND` |
| `redis-cli` | `NOT_FOUND` |
| `Memurai` (`C:\Program Files\Memurai\memurai.exe`) | `False` |

---

## 2. Docker Verification Status: **`NOT VERIFIED LOCALLY`**

- **Static Config Inspection (NOT runtime verification):** `backend/Dockerfile` specifies `python:3.11-slim`, creates and switches to non-root `appuser`, exposes `8000`, defines `HEALTHCHECK` against `/health`, and starts Uvicorn with `--proxy-headers --timeout-graceful-shutdown 30`.
- **Unverified Runtime Checks:** Image build, non-root `whoami`, `/health` and `/ready` against PostgreSQL 18, container env validation, DB/Redis connectivity, PDF export in container, image layer secret scan, graceful SIGTERM shutdown.
- **Required External Execution:** GitHub Actions job **`docker-verify`** in `.github/workflows/ci.yml`.

## 3. Redis 7 Multi-Worker Verification Status: **`NOT VERIFIED LOCALLY`**

- **Static Code Inspection (NOT runtime verification):** `backend/app/services/realtime.py` implements lazy `redis` import, `RedisPubSubTransport` with exponential-backoff reconnection, origin-worker suppression, `event_id` deduplication, outlet-scoped delivery (`allowed_outlet_ids`), sensitive-key stripping, and graceful degradation (`degraded=True`, `redis_connected=False`) when Redis is unreachable.
- **Unverified Runtime Checks:** Real Redis 7 connection & health, two-process event fan-out, cross-worker outlet isolation, live reconnection after outage, `tests/test_redis_multiprocess.py` (skipped in both PG 18.4 and SQLite runs because `REDIS_URL` was unset).
- **Required External Execution:** GitHub Actions job **`backend-postgres-redis`** in `.github/workflows/ci.yml`.
