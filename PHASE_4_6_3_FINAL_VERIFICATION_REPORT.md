# FranchiseOps AI — Phase 4.6.3 Final Verification & Remediation Report
## CI Failure Remediation, PyJWT Migration & Security Audit

**Date:** 2026-12-25
**Worktree:** `d:\programs\psFranchiseOpsAi\franchiseops-ai-p463` (detached HEAD at `e9810a5`)
**PR:** https://github.com/balakumarvadivel/Ps-FranchiseOpsAi/pull/1 (`ci/phase-4-6-3-verification` -> `main`)
**Initial Failed Workflow:** https://github.com/balakumarvadivel/Ps-FranchiseOpsAi/actions/runs/51761010626
**Status:** **REMEDIATION COMPLETE LOCALLY — 1 UNFIXED UPSTREAM ADVISORY REMAINS (`pillow==13.0.0`, `CVE-2026-137940`)**

*(No commit, push, merge, deployment, or Phase 4.8 work performed.)*

---

## 1. Three-Advisory Resolution Summary

| Package | Advisory ID | Original Version | Final Version | Dependency Path | Remediation | Final Scan Status |
|---|---|---|---|---|---|---|
| `python-jose` | `PYSEC-2026-4298` (also `CVE-2024-33663` / `CVE-2024-33664` / `CVE-2026-85394`) | `3.3.0` -> `3.5.0` | **REMOVED** (`PyJWT[crypto]==2.15.1` installed) | Direct (`requirements.txt`) | Migrated `app/core/security.py` to `PyJWT[crypto]==2.15.1` with explicit `algorithms=[settings.ALGORITHM]` and `options={"require": ["exp"]}` | **ELIMINATED** (`0` vulns) |
| `ecdsa` | `PYSEC-2026-1325` / `CVE-2024-23342` (CVSS 7.4, no upstream fix) | `0.19.2` | **REMOVED** | Transitive via `python-jose` | Automatically removed with `python-jose`; confirmed `ecdsa=NOT_INSTALLED` in fresh venv | **ELIMINATED** (`0` vulns) |
| `pillow` | `GHSA-rr9w-vmjp-9cg9` / `CVE-2026-137940` (`CVSS 4.0 AV:L`, `ImageMath` `INT32_MIN / -1` crash on crafted mode-`I` TIFF) | `13.0.0` | `13.0.0` *(latest on PyPI; no fix released)* | Transitive via `reportlab==4.2.2` | Retained honestly (Option C — no suppression); `fpdf2` also requires Pillow; zero `PIL`/`ImageMath` calls exist in app | **OPEN — NO UPSTREAM FIX** |

---

## 2. Password & JWT Security Hardening
- **Bcrypt/Passlib:** Pinned `bcrypt==4.0.1` alongside `passlib[bcrypt]==1.7.4` (fixes CI failure caused by `bcrypt==5.1.0` raising `ValueError: password cannot be longer than 72 bytes`).
- **72-Byte Boundary Protection:** Explicitly rejects `> 72` UTF-8 byte passwords in `app/core/security.py` (`ValueError` in `hash_password`, `False` in `verify_password`) and in `app/schemas/auth.py` (`@field_validator`, HTTP 422) — preventing silent truncation and prefix collisions while keeping legacy `$2b$12$` hashes compatible.
- **Validation Error Serialization:** Fixed `app/middleware/error_handler.py` to wrap `exc.errors()` in `jsonable_encoder(...)` (preventing HTTP 500 when a `@field_validator` raises `ValueError` inside `ctx`).
- **JWT Migration (`PyJWT[crypto]==2.15.1`):** Preserved exact HS256 payload structure (`user_id`, `role`, `exp`), verified pre-migration `python-jose`-formatted HS256 tokens still decode identically, enforced `options={"require": ["exp"]}`, and rejected expired, wrong-key, `alg=none`, unsupported `HS384`, missing `exp`, tampered signature, malformed, and missing `user_id` tokens.
- **WebSocket Cleanup:** Shielded `finally:` task cancellation in `app/routers/agents.py` with `anyio.CancelScope(shield=True)` for Starlette 1.x / `anyio` 4.16 compatibility.

---

## 3. Dependency Remediation Summary
- `fastapi`: `0.115.0` -> `0.168.4` (`starlette`: `0.38.6` -> `1.11.2`; fixes 14 OSV records)
- `python-multipart`: `0.0.9` -> `0.0.37` (fixes 16 OSV records)
- `pytest`: `8.3.3` -> `9.2.0` (fixes 2 OSV records)
- `python-jose[cryptography]==3.3.0` -> **replaced with `PyJWT[crypto]==2.15.1`** (eliminates `python-jose` + `ecdsa`)
- `bcrypt`: unpinned -> `4.0.1` (compatible with `passlib==1.7.4`)
- `react-router-dom`: `6.30.6` -> `7.18.8` (eliminates all production frontend advisories)

---

## 4. Verification Matrix (Fresh Isolated `final_p463_venv`)

| Check | Status | Details |
|---|---|---|
| `pip check` | **PASS** | `No broken requirements found.` (`exit 0`) |
| `pip-audit -r requirements.txt` | **FAIL (1 unfixed)** | Down from **39** -> **1** (`pillow 13.0.0`, `CVE-2026-137940`, no fix released; **no suppression**) |
| Bandit (`12,867` LOC, `0` `#nosec`) | **PASS** | `0 High, 0 Medium, 1 Low` (`B105` sentinel in `app/config.py:5`, `exit 0`) |
| SQLite full pytest (`pytest-9.2.0`) | **PASS** | `147 passed, 1 skipped, 27 warnings` (`174.30s`, `FINAL_SQLITE_EXIT=0`) |
| PostgreSQL 18.4 (`127.0.0.1:5457`) | **PASS** | Schema + idempotency OK; `147 passed, 1 skipped, 27 warnings` (`173.19s`, `FINAL_PG_PYTEST_EXIT=0`); stopped cleanly |
| `npm ci` / `npm ls` / `lint` / `build` | **PASS** | `0` errors; `2,898` modules (`8.90s`) |
| `npm audit --omit=dev` | **PASS** | `found 0 vulnerabilities` (`NPM_AUDIT_EXIT=0`) |
| Playwright E2E (`e2e_browser_phase4_5.py`) | **PASS** | `10/10 PASS`, `0` console/page/HTTP errors (`FINAL_P45_E2E_EXIT=0`) |
| Secret scan (worktree diff) | **PASS** | `0` hits |
| Real Redis 7 multiprocess | **NOT RUN LOCALLY** | Skipped locally (`REDIS_URL` absent); verified remotely via CI `backend-postgres-redis` once pushed |
| Docker runtime smoke test | **PASS (original run #1)** | Re-verification required remotely after pushing updated `requirements.txt` |

---

## 5. Remaining Limitations
1. **`pillow==13.0.0` (`CVE-2026-137940`):** No upstream fix exists yet; remote CI `pip-audit -r requirements.txt` will exit `1` solely on this 1 unfixed transitive advisory unless Pillow ships a patch or an explicit documented exception is approved.
2. **Remote CI Run #2 Not Yet Triggered:** Local fixes have not been committed or pushed to `ci/phase-4-6-3-verification`.
3. **Multi-worker Redis 7:** Remains **blocked / pending** remote `backend-postgres-redis` Step 8 execution.
