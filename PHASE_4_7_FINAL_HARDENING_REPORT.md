# FranchiseOps AI — Phase 4.7 Final Hardening & Verification Report
## External Integration & Connector Foundation

**Date:** 2026-12-25
**Repository:** `d:\programs\psFranchiseOpsAi\franchiseops-ai`
**Branch:** `feature/phase-4-7-integrations`
**Starting `HEAD`:** `7832477c1e7475d277c66cb12b93bd008e6d6e3d` *(uncommitted working changes only; no commits/pushes performed)*
**Overall Classification:** **`CONDITIONALLY VERIFIED — PHASE 4.7 HARDENING`**

---

## A. Executive Summary

A targeted security and reliability hardening pass was completed on **Phase 4.7 — External Integration & Connector Foundation**, eliminating real SSRF/DNS-rebinding, distributed-locking, webhook-timestamp, checkpoint-integrity, and credential-hygiene defects without rewriting working subsystems, modifying Phase 4.6.3/`main`, or starting Phase 4.8.

- **Key vulnerabilities/defects fixed:** DNS rebinding TOCTOU (now IP-pinned per hop via `_PinnedIPNetworkBackend`), fail-open IPv6 zone-ID parsing, cross-origin redirect credential leakage, proxy env-var bypass (`trust_env=False`), unbounded HTTP response buffering (`MAX_RESPONSE_BYTES`), `httpx` INFO query-string logging, process-local-only sync locking (now PostgreSQL session advisory locks on dedicated `AUTOCOMMIT` connections), multi-worker-unsafe startup recovery, `NaN`/`Inf` webhook timestamp bypass, unbounded webhook event retries, chunked/early `Content-Length` webhook payload guard, non-webhook endpoint acceptance, silent cursor advancement on `partially_completed`/`failed` syncs, unhandled sync exception finalization, `basic_env` / `fetch_records` missing-credential checks, and `max_retries=0` override bug.
- **Why `CONDITIONALLY VERIFIED` (not unqualified `VERIFIED`):**
  1. `pip-audit` on this branch's pre-`70ac8f6` `backend/requirements.txt` reports **39 vulnerabilities in 6 packages** (`python-jose`, `python-multipart`, `pytest`, `starlette`, `ecdsa`, `pillow==13.0.0` `CVE-2026-137940`). Phase 4.6.3 (`b12e1a9`) already eliminated 38 of 39 records, leaving only the upstream-pending `pillow==13.0.0` exception.
  2. `npm audit --omit=dev` on this branch reports **2 vulnerabilities** (`react-router` high, `react-router-dom` moderate), also already remediated on Phase 4.6.3 (`70ac8f6`), not merged into Phase 4.7 yet.
  3. Live Redis 7+ multi-worker test (`test_redis_multiprocess.py`) and Docker build/smoke test are unavailable in this local Windows host (no Redis server, `docker: NOT FOUND`).
  4. No live third-party POS, ERP, HRIS, or SMTP accounts are connected in this environment.

---

## B. Audit Findings

| ID | Severity | File / Function | Original Behavior | Impact | Status / Fix |
|---|---|---|---|---|---|
| **A1** | **High** | `connector_security.py` (`validate_outbound_url`), `connector_adapters.py` (`_safe_http_request`) | Resolved DNS once in Python, then called normal `httpx.Client` which re-resolved DNS | DNS rebinding TOCTOU window | **Fixed** — `validate_and_resolve_outbound_url()` + `_PinnedIPNetworkBackend` pins TCP connect directly to pre-validated IPs while keeping original host for TLS SNI, cert verification, and `Host` header |
| **A2** | **High** | `connector_adapters.py` (`_safe_http_request`) | Forwarded identical `headers` across redirects (`301/302/303/307/308`) | Leaks `Authorization`, `X-API-Key`, `Cookie`, and custom auth headers cross-origin or on `https→http` downgrade | **Fixed** — strips sensitive headers on any origin change or scheme downgrade; converts `303` to `GET` and clears body |
| **A3** | **Medium** | `connector_adapters.py` (`_safe_http_request`) | Used default `httpx.Client` (`trust_env=True`) | `HTTP_PROXY`/`HTTPS_PROXY` env vars could bypass SSRF policy | **Fixed** — `trust_env=False` enforced on every per-hop client |
| **A4** | **Medium** | `connector_security.py` (`validate_outbound_url`) | `except ValueError: continue` silently skipped unparseable/zone-ID `getaddrinfo` addresses | Fail-open SSRF bypass on IPv6 `%zone` addresses | **Fixed** — `_parse_ip_strict()` rejects `%` zone IDs and unparseable addresses (fail-closed); added trailing-dot, `6to4`, `teredo`, `site_local`, CGNAT, and RFC 2544/TEST-NET blocks |
| **A5** | **Medium** | `connector_adapters.py` (`_safe_http_request`) | `client.request()` buffered full upstream body with no cap | Unbounded memory / OOM DoS from large responses | **Fixed** — streaming `client.stream()` with hard `MAX_RESPONSE_BYTES` (5 MB) cap |
| **A6** | **Medium** | `connector_adapters.py` (module logger & timeout handler) | `httpx` logged full URLs (with query params) at `INFO`; `TimeoutException` echoed raw `exc` | Query-string API keys/tokens could appear in logs/diagnostics | **Fixed** — raised `httpx`/`httpcore` logger level to `WARNING`; masked URLs in timeout/network errors |
| **A7** | **Low** | `connector_adapters.py` (`GenericRestAdapter`, `build_auth_headers`) | `max_retries=0` turned into `1`; `auth_header_name` didn't block hop-by-hop/CRLF headers | Unexpected retries; header injection risk | **Fixed** — `_parse_bounded_retries()` preserves `0`; strict header-name filter |
| **B1** | **High** | `connector_engine.py` (`_get_connector_lock`) | In-process `threading.Lock` dict only | Concurrent duplicate syncs across multiple FastAPI workers on PostgreSQL | **Fixed** — `acquire_connector_lock()` acquires BLAKE2b 64-bit PG session advisory lock on a dedicated `AUTOCOMMIT` connection (zero open txn across HTTP calls, same-connection unlock in `finally:`); SQLite retains isolated single-process `threading.Lock` fallback |
| **B2** | **Medium** | `connector_engine.py` (`recover_interrupted_syncs`) | Unconditionally marked all `running` sync runs as `failed` on startup (and interim batch commit ran after releasing per-connector locks) | Worker B startup could abort Worker A's live sync or release lock before commit completed | **Fixed** — checks non-blocking `acquire_connector_lock()` per connector, re-fetches run with `status == 'running'`, and commits (or rolls back) **inside** each connector's lock so one failure never rolls back earlier recoveries |
| **B3** | **Medium** | `connector_engine.py` (`run_connector_sync`) | No `BaseException` rollback/finalizer around sync body | Unexpected exception/cancellation could leave sync stuck in `running` | **Fixed** — rolls back dirty state, marks run `failed` with exception class name, releases lock, re-raises |
| **C1** | **Medium** | `connector_security.py` (`validate_credential_ref_key`, `reject_plaintext_secrets_in_config`) | Small forbidden ref list (`SECRET_KEY`, `DATABASE_URL`) and missed `AKIA`, `ghs_`, JWT `eyJ...`, `passphrase`, `dsn`, `connection_string`, URLs with `user:pass@` | Accidental exposure or reference of core secrets | **Fixed** — expanded `FORBIDDEN_CREDENTIAL_REFS` and recursive config secret detection |
| **C2** | **Medium** | `connector_adapters.py` (`GenericRestAdapter._build_auth`, `fetch_records`) | `basic_env` lacked missing-credential check; `fetch_records` sent unauthenticated calls if env var removed | Silent unauthenticated outbound syncs after rotation/deletion | **Fixed** — unified fail-closed `missing_credential` check across `bearer_env`, `api_key_header_env`, and `basic_env` in both `test_connection` and `fetch_records` |
| **D1** | **High** | `connector_security.py` (`verify_webhook_timestamp`) | `float("nan")` made `abs(current - nan) > tolerance` evaluate to `False` | `X-FranchiseOps-Timestamp: NaN` completely bypassed webhook freshness check | **Fixed** — rejects non-finite timestamps via `math.isfinite(ts)` |
| **D2** | **Medium** | `routers/integrations.py` (`receive_webhook`) | Accepted webhooks on any connector type; called `await request.body()` before size check | Non-webhook connectors exposed; unbounded body read before `413` | **Fixed** — requires `auth_method == "hmac_sha256_env"`; early `Content-Length` check + bounded streaming read (`MAX_WEBHOOK_PAYLOAD_BYTES`) |
| **D3** | **Medium** | `connector_engine.py` (`retry_failed_event`, `ingest_webhook_event`) | Unlimited manual retries; concurrent `IntegrityError` duplicate path skipped delivery attempt log | Retry storm/unbounded attempts; audit gap on concurrent replay | **Fixed** — `MAX_EVENT_RETRY_ATTEMPTS = 5`; concurrent duplicate branch logs `ConnectorDeliveryAttempt(outcome="duplicate")` |
| **E1** | **High** | `connector_engine.py` (`run_connector_sync`) | Advanced `cp.cursor_value` even on `partially_completed` / `failed` sync runs | Silent permanent skipping / data loss of rejected records | **Fixed** — advances `cursor_value` and `last_synced_at` **only** when `run.status == "completed"` |

---

## C. DNS Rebinding & SSRF Architecture

- **Single-shot validation & pinning:** `validate_and_resolve_outbound_url()` validates URL scheme, rejects embedded credentials/control chars/trailing-dot blocked hosts/zone-IDs/disallowed IPv4 & IPv6 ranges (including `ipv4_mapped`, `sixtofour`, `teredo`, `site_local`, `100.64.0.0/10`, `198.18.0.0/15`, `192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`, `240.0.0.0/4`, cloud metadata IPs), checks **every** resolved address fail-closed, and returns `(normalized_url, hostname, port, approved_ips)`.
- **Transport pinning:** `_PinnedIPNetworkBackend(httpcore.SyncBackend)` verifies the requested host matches `expected_host` and connects TCP strictly to `approved_ips` — **zero second DNS lookup** occurs at connect time.
- **Private API / version-sensitivity disclosure:** `_build_pinned_client()` reassigns `transport._pool` and reads `transport._pool._ssl_context` — private underscored attributes verified on **`httpx==0.27.2` + `httpcore==1.0.9`**, not public guaranteed APIs. Re-verify this helper on any future `httpx`/`httpcore` upgrade.
- **TLS & `Host` preservation:** `httpcore` continues receiving the original hostname on its origin object, keeping TLS SNI (`server_hostname`), `check_hostname=True`, `verify_mode=ssl.CERT_REQUIRED`, and the HTTP `Host` header bound to the original hostname.
- **Pool & proxy isolation:** Each hop uses a fresh `httpx.Client(trust_env=False, follow_redirects=False, verify=True, transport=...)` with `max_keepalive_connections=0`.
- **Redirect handling:** Every hop (`<=3`) re-runs `resolve_redirect_and_validate()`; cross-origin redirects and `https→http` downgrades strip `Authorization`, `Proxy-Authorization`, `Cookie`, `X-API-Key`, custom `auth_header_name`, and any header containing `secret`/`token`/`api-key`. `303` converts `POST` to `GET` without JSON body (`301`/`302` method semantics unchanged; built-in callers use `GET`).
- **Test evidence (distinguishing mocked vs real-network checks):**
  - **Mocked unit check:** `test_dns_rebinding_toctou_pinned_backend_uses_only_approved_ip` mocked `socket.getaddrinfo` and intercepted `connect_tcp` to prove single DNS call (`["rebind-target.example"]`), pinned target `("93.184.216.34", 443)` despite DNS flipping to `169.254.169.254`, `trust_env is False`, `follow_redirects is False`, `check_hostname is True`, and `verify_mode == ssl.CERT_REQUIRED`. **No end-to-end TLS handshake against a real CA-signed HTTPS server was executed in this review.**
  - **Targeted internal check (this review):** Confirmed `httpx==0.27.2` / `httpcore==1.0.9`, `pool._network_backend` is `_PinnedIPNetworkBackend`, `max_keepalive_connections=0`, `verify_mode=2` (`CERT_REQUIRED`), and host-mismatch rejection (`ConnectError: Pinned transport refused unexpected host 'evil.example'.`).
  - **Real dual-loopback HTTP tests:** Verified cross-origin credential stripping, `303` `POST→GET`, timeout masking, and streaming response size cap against real local TCP HTTP servers.
- **Residual production network control:** Pair application-level DNS pinning with production egress firewall rules blocking RFC1918, loopback, link-local, and cloud metadata IPs at the network layer.

---

## D. PostgreSQL Multi-Worker Synchronization

- **Lock key strategy:** `connector_advisory_lock_key(connector_id)` computes a deterministic signed 64-bit integer from `BLAKE2b("franchiseops:connector_sync:<id>", digest_size=8)` — disjoint from `scheduler.py` `JOB_LOCK_IDS` (`460000101–460000103`).
- **Connection lifecycle:** On PostgreSQL, `acquire_connector_lock()` checks out a dedicated `AUTOCOMMIT` connection from `db.get_bind().connect()`. No DB transaction is held open during external HTTP calls. `pg_advisory_unlock` runs on the **exact same connection** in `finally:`, followed by `close()` (and `invalidate()` on unlock failure). On unexpected worker crash/disconnect, PostgreSQL automatically drops the session advisory lock.
- **Intra-process & SQLite fallback:** An in-process `threading.Lock` fast-path prevents unnecessary DB roundtrips inside one worker and provides single-process locking on SQLite. **SQLite fallback does NOT provide multi-worker distributed guarantees.**
- **Real multi-process proof (PostgreSQL 18.4, `127.0.0.1:5455`):** `test_postgres_advisory_lock_multiprocess_contention_and_recovery` spawned **two genuinely independent OS Python processes**:
  - Worker A acquired the advisory lock on its own PG connection (`LOCKED`).
  - Worker B returned `BUSY`.
  - FastAPI-process `acquire_connector_lock()` returned `False`.
  - `recover_interrupted_syncs()` returned `0` (did **not** clobber Worker A's live `running` sync).
  - `run_connector_sync()` returned `skipped_locked`.
  - Worker A was hard-killed (`proc_a.kill()`, no unlock call); PostgreSQL auto-released the lock, allowing immediate re-acquisition and subsequent recovery of the orphaned `running` run to `failed`.
- **Remaining limitations (independent review findings):**
  1. **Connection-pool sizing:** On PostgreSQL, each active sync checks out **2** connections (`db` session + dedicated `AUTOCOMMIT` lock connection). Size SQLAlchemy `pool_size`/`max_overflow` accordingly under high concurrent sync load.
  2. **Live Redis 7+ WS fan-out:** Multi-worker lock test verifies PostgreSQL advisory locking across OS processes; live Redis 7+ WebSocket pub/sub multi-worker fan-out remains untested locally (covered by CI on Phase 4.6.3).
  *(The `recover_interrupted_syncs()` unlock-before-commit race identified during independent review has been **fixed & verified** on both SQLite and PostgreSQL 18.4: `test_recover_interrupted_syncs_commits_under_lock_and_isolates_failures` confirmed the advisory lock remains held during `db.commit()`, commit failures isolate cleanly per connector, locks release on both success and failure, and re-runs are idempotent.)*

---

## E. Credential & Webhook Security

- **Credentials:** Only UPPER_SNAKE_CASE env var reference names are stored (never raw secrets). `FORBIDDEN_CREDENTIAL_REFS` blocks core system secrets (`SECRET_KEY`, `DATABASE_URL`, `TEST_DATABASE_URL`, `TEST_PG_URL`, `SQLALCHEMY_DATABASE_URL`, `REDIS_URL`, `PGPASSWORD`, `POSTGRES_PASSWORD`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `GOOGLE_APPLICATION_CREDENTIALS`, `GITHUB_TOKEN`, `GH_TOKEN`, `SMTP_PASSWORD`, `SMTP_USERNAME`, `PATH`, `HOME`, `USERPROFILE`). Zero secret leakage confirmed across API responses, health checks, rotation, audit logs, timeout errors, and `caplog`.
  - **Heuristic limit disclosure:** `_looks_like_secret_value()` catches known prefixes (`sk_live_`, `ghp_`, `ghs_`, `AKIA`, `AIza`, `xoxb-`, `xoxp-`), `Bearer `, 3-part JWTs, PEM blocks, and `user:pass@` URLs. It cannot detect arbitrary opaque random strings placed under innocuous config keys — indirect env-ref attachment remains the primary control.
  - **Minor observability gap:** `run_connector_sync()`'s `except BaseException:` finalizer rolls back and marks the run `failed`, but does not write a `DecisionAuditLog` row in that exception branch.
- **Webhooks:** HMAC-SHA256 verified via `hmac.compare_digest` over `<timestamp>.<raw_body>`; deduplication binds strictly to HMAC-signed body `event_id` or raw-body SHA-256 (unsigned `X-Idempotency-Key` ignored); non-finite timestamps (`NaN`, `inf`, `-inf`) rejected (`401`); non-webhook connectors rejected (`400`); streaming byte limit (`256 KB`) returns `413`; cross-connector isolation verified; retry capped at `5` attempts (`409`); **real concurrent duplicate delivery** verified on PostgreSQL 18.4 (`['duplicate', 'processed']`, same event ID).

---

## F. Sync Reliability

- Incremental checkpoints advance **only** when `run.status == "completed"` (zero errors/rejections). On `partially_completed` or `failed`, `cursor_value` stays intact so rejected items remain retriable (with idempotent upsert).
- Unexpected exceptions/cancellations roll back partial DB writes, finalize the sync run as `failed`, and always release the connector lock.
- Event delivery guarantee is **at-least-once with idempotent deduplication** (unique `(connector_id, idempotency_key)` constraint + `dedup_key` into `dispatch_event`), not claimed as global exactly-once across external networks.

---

## G. Verification Matrix

| Verification | Result | Evidence |
|---|---|---|
| **SQLite backend** | **PASS** | `160 passed, 2 skipped, 22 warnings` in `98.37s` (`SQLITE_FULL_EXIT=0`; skips: PG-only multi-process lock test, Redis-only test) |
| **PostgreSQL 18.4 backend** | **PASS** | `161 passed, 1 skipped, 1 warning` in `255.53s` (`PG_FULL_EXIT=0`, isolated cluster `127.0.0.1:5455`; skip: `test_redis_multiprocess.py`) |
| **Real multi-worker test (PG advisory lock)** | **PASS** | `test_postgres_advisory_lock_multiprocess_contention_and_recovery` PASSED with 2 OS processes + `kill()` auto-release on PostgreSQL 18.4 |
| **Real multi-worker test (Redis 7+ WS)** | **SKIPPED** | `test_redis_multiprocess.py` skipped locally (no Redis 7+ server on Windows host) |
| **SSRF & DNS rebinding tests** | **PASS** | Initial full runs: `test_phase4_7_hardening.py` + `test_phase4_7_integrations.py` (re-run targeted after recovery fix: SQLite `17 passed, 1 skipped`, PG 18.4 `18 passed, 0 skipped`) |
| **Recovery race fix (targeted)** | **PASS** | `test_recover_interrupted_syncs_commits_under_lock_and_isolates_failures` — SQLite `TARGETED_SQLITE_EXIT=0` (`17 passed, 1 skipped, 20.94s`), PG 18.4 (`127.0.0.1:5456`) `TARGETED_PG_EXIT=0` (`18 passed, 1 warning, 39.58s`) |
| **Webhook tests** | **PASS** | Includes `NaN`/`Inf` reject, non-webhook `400`, retry cap `409`, streaming `413`, cross-connector isolation, real PG concurrent dup `['duplicate', 'processed']` |
| **Credential tests** | **PASS** | Expanded denylist, secret value detection, missing auth on test/fetch, rotation, zero leakage in API/logs/errors |
| **Frontend lint** | **PASS** | `eslint src --ext js,jsx` — `0 errors, 0 warnings` (`ESLINT_EXIT=0`) |
| **Frontend build** | **PASS** | `vite build` — `2,894 modules transformed` in `8.52s` (`BUILD_EXIT=0`) |
| **Playwright Phase 4.5 E2E** | **PASS** | `10/10 PASS` (`P45_E2E_EXIT=0`, `0` console/page/HTTP errors) against isolated PG 18.4 |
| **Playwright Phase 4.7 E2E** | **PASS** | `8/8 checks PASS` (`P47_E2E_EXIT=0`, `0` console/page/HTTP errors) against isolated clean PG 18.4 DB |
| **Bandit SAST** | **PASS** | `16,042` LOC, `0` skipped, `0` `#nosec`, **`High: 0 | Medium: 0 | Low: 1`** (intentional `B105` sentinel in `app/config.py:5`), `BANDIT_LL_EXIT=0` |
| **pip-audit (Phase 4.7 branch)** | **FAIL (39 records)** | `Found 39 known vulnerabilities in 6 packages` (`python-jose`, `python-multipart`, `pytest`, `starlette`, `ecdsa`, `pillow==13.0.0` `CVE-2026-137940`) — branch predates Phase 4.6.3 `70ac8f6` (which eliminated 38/39; Pillow remains upstream-pending until `13.1.0`) |
| **npm audit (`--omit=dev`)** | **FAIL (2 advisories)** | `react-router` (high) & `react-router-dom` (moderate) — branch predates Phase 4.6.3 `70ac8f6` (`react-router-dom@7.18.8`) |
| **Docker** | **NOT RUN** | `docker: NOT FOUND` on this Windows host |
| **Migrations (PG 18.4)** | **PASS** | Upgrade `57` → idempotent re-run `57` → rollback `49` → re-upgrade `57`; `SCHEMA_TABLE_COUNT=57`, `ORM_TABLE_COUNT=57`, `SCHEMA_ONLY=[]`, `ORM_ONLY=[]` |

---

## H. Preservation Report & Exact Inventory

- **Active branch:** `feature/phase-4-7-integrations` at `7832477c1e7475d277c66cb12b93bd008e6d6e3d` (no commits, pushes, merges, or rebases)
- **Phase 4.6.3 worktree & remote:** untouched at `b12e1a962ae2929d73d6ed600ee653eab9244ac9`; PR #1 open & unmerged (`refs/pull/1/head=b12e1a9...`, `refs/pull/1/merge=b0208f6...`)
- **`main` (local & remote):** untouched at `3c41040f5a89bb6ba7f7c60ec46f88413259e824`
- **Original Windows PostgreSQL 18 (`postgresql-x64-18`, port `5432`):** `Running` (`Auto`), TCP `5432=True` (untouched)
- **Temporary services cleaned up:** ports `8012`, `5175`, `5455` free; `pg18_p47h_data` & log deleted
- **`.env` files:** `backend\.env=True`, `frontend\.env=True` (never read or exposed)
- **Modified tracked files (`6` total):**
  1. `PHASE_4_6_3_FINAL_VERIFICATION_REPORT.md` *(pre-existing local modification — untouched)*
  2. `backend/app/routers/integrations.py`
  3. `backend/app/services/connector_adapters.py`
  4. `backend/app/services/connector_engine.py`
  5. `backend/app/services/connector_security.py`
  6. `backend/tests/test_phase4_7_integrations.py`
- **New Phase 4.7 untracked files (`2`):**
  1. `backend/tests/test_phase4_7_hardening.py`
  2. `PHASE_4_7_FINAL_HARDENING_REPORT.md`
- **Untracked generated artifacts (preserved, none deleted):**
  - `backend/app/generated_reports/overall_*.csv`: **`46` untracked** (`44` pre-existing + `2` new from pytest runs: `overall_8aadf646.csv`, `overall_aa60c250.csv`), plus `2` tracked CSVs = **`48` total on disk**.
  - `4` Playwright screenshots in repo root (`p45_action_completed.png`, `p45_audit_trail.png`, `p45_recommendations.png`, `p45_workflow_paused.png`).
- **Secret scan:** `6` Phase 4.7 code/test files scanned (`connector_security.py`, `connector_adapters.py`, `connector_engine.py`, `integrations.py`, `test_phase4_7_integrations.py`, `test_phase4_7_hardening.py`) → **`0` real secrets** (4 regex hits are defensive prefix tuples or fake test literals; this markdown report was not in the regex scan and contains no secrets).
- **Evidence provenance note:** All pytest (`task-2348.log`, `task-2360.log`), Playwright (`task-2370.log`), frontend lint/build/`npm audit` (`task-2335.log`), and `pip-audit` (`task-2345.log`) log files were confirmed present in `.system_generated/tasks/` during this review; full 162-test suites were **not** re-run per review scope (results labeled from those prior executions in this session).

### Selective Dependency Compatibility Plan (Phase 4.6.3 `70ac8f6` → Phase 4.7)
Exact diff between `7832477` (Phase 4.7) and `b12e1a9` (Phase 4.6.3) shows **zero file overlap** with Phase 4.7 hardening edits:
- **`backend/requirements.txt`:** `fastapi==0.115.0 → 0.168.4`, `python-jose[cryptography]==3.3.0 → PyJWT[crypto]==2.15.1`, add `bcrypt==4.0.1`, `python-multipart==0.0.9 → 0.0.37`, `pytest==8.3.3 → 9.2.0` (`httpx==0.27.2` unchanged — preserves `_PinnedIPNetworkBackend` compatibility).
- **Companion code files from `70ac8f6`:** `backend/app/core/security.py`, `backend/app/schemas/auth.py`, `backend/app/middleware/error_handler.py`, `backend/app/routers/agents.py`, `backend/tests/test_auth_integration.py`.
- **`frontend/package.json` + `package-lock.json`:** `react-router-dom ^6.26.2 → ^7.18.8`.
- **Open upstream exception (unchanged on both branches):** `pillow==13.0.0` (`CVE-2026-137940`, transitive via `reportlab==4.2.2`) remains unsuppressed until official Pillow `13.1.0` (targeted `2027-01-02`).

---

## I. Outstanding Risks

1. **Branch dependency lag (High/Moderate):** `feature/phase-4-7-integrations` branched from `e9810a5` before Phase 4.6.3's `70ac8f6` security upgrades (`39` `pip-audit` records + `2` `npm audit` records). Merging/rebasing with Phase 4.6.3 (once authorized) removes 38/39 Python advisories and both React Router advisories.
2. **Unresolved upstream Pillow CVE (`CVE-2026-137940`, Moderate):** Still present in `pillow==13.0.0` (transitive via `reportlab==4.2.2`). Official `13.1.0` targeted for `2027-01-02`. Security exception retained unsuppressed.
3. **No live external vendor connections:** `pos_inventory_base`, `hr_workforce_base`, and `smtp_email` remain honestly unconfigured/contract-only until real vendor/SMTP credentials are supplied.
4. **Local infrastructure gaps:** Live Redis 7+ multi-worker WebSocket test and Docker build/smoke test could not execute locally on this Windows host.
5. **Production egress defense-in-depth:** Application-layer DNS pinning is implemented, but network egress firewall rules blocking RFC1918/link-local/metadata IPs are still recommended for production.

---

## J. Final Classification & Commit Decision

- **Hardening Verification Status:** **`CONDITIONALLY VERIFIED — PHASE 4.7 HARDENING`** *(residual items are unmerged Phase 4.6.3 dependency upgrades, upstream-pending `pillow==13.0.0` `CVE-2026-137940`, local Docker/Redis 7+ unavailability, no live vendor credentials, and mocked vs CA-signed TLS test distinction)*
- **Commit Preparation Decision:** **`READY FOR PHASE 4.7 COMMIT`**

The `recover_interrupted_syncs()` transaction boundary fix is implemented and verified on both SQLite (`17 passed, 1 skipped`) and isolated PostgreSQL 18.4 (`18 passed, 0 skipped`). Bandit remains `0 High, 0 Medium, 1 Low` (`16,042` LOC). No commits, pushes, merges, deployments, or Phase 4.8 changes were performed.
