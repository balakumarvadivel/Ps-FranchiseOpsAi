# FranchiseOps AI — Module 7.7: Security Remediation & Audit Report

**Date:** 2026-12-27  
**Worktree:** `d:\programs\psFranchiseOpsAi-module7`  
**Branch:** `feature/module-7-agentic-automation`  
**HEAD:** `4265cd7c5e7e644697c9685d1f7fd2fdb9094f60`

---

## 1. Pillow `CVE-2026-137940` (`GHSA-rr9w-vmjp-9cg9`) Fresh Assessment

- **Package & Version:** `pillow==13.0.0` (transitive dependency via `reportlab==4.2.2`)
- **Live PyPI Check (`https://pypi.org/pypi/pillow/json`, executed 2026-12-27):**
  - `PYPI_LATEST: 13.0.0`
  - `PYPI_13_RELEASES: ['13.0.0']` (`13.1.0` is **NOT** yet published on PyPI)
  - `PYPI_REQUIRES_PYTHON: >=3.11`
- **Live OSV Check (`https://api.osv.dev/v1/vulns/GHSA-rr9w-vmjp-9cg9`):**
  - `OSV_ALIASES: ['CVE-2026-137940']`
  - `OSV_MODIFIED: 2026-12-22T00:45:13.627279936Z`
  - Affected range: `introduced: "0"`, `last_affected: "13.0.0"` (no patched PyPI release exists yet)
- **`pip-audit -r requirements.txt` (executed now):** `PIPAUDIT_EXIT=1` — sole finding: `pillow 13.0.0 CVE-2026-137940`.
- **Direct Application Usage Audit:**
  - `Select-String` across `backend/app/**/*.py` found **zero** direct imports of `PIL`, `Pillow`, or `ImageMath`.
  - Only `backend/app/services/report_service.py` (lines 145–148) imports `reportlab` for tabular PDF export (`SimpleDocTemplate`, `Table`, `Paragraph`).
  - Live ReportLab smoke test executed now: `REPORTLAB_PDF_SMOKE=OK bytes= 1444`.
- **Vulnerability Reachability:** Exploit requires decoding a crafted mode-`I` TIFF containing `INT32_MIN` and applying `ImageMath` `DIV_I`/`MOD_I` with `-1`. FranchiseOps AI does **not** accept untrusted TIFF uploads or invoke `ImageMath`.
- **Remediation Classification:** **`SECURITY EXCEPTION PROPOSED — PENDING OWNER ACCEPTANCE`**  
  *(Not remediated, not suppressed, and **not** claimed accepted without explicit owner sign-off.)*
- **Proposed Compensating Controls & Reassessment:**
  - ID: `SEC-EXC-2026-PILLOW-137940`
  - Maintain zero direct `PIL`/`ImageMath` calls; keep tabular-only ReportLab usage.
  - Re-check PyPI for `pillow>=13.1.0` weekly / upon release (target reassessment: **2027-01-05**).

---

## 2. Integrated Module 7 Security Audit Summary

| Control Area | Verification Evidence | Status |
| --- | --- | --- |
| **Bandit static analysis (`app`)** | `38,848` LOC, `0` High, `0` Medium, `4` Low, `0` skipped (`BANDIT_EXIT=0`) | **PASS** |
| **Frontend `npm audit --omit=dev`** | `found 0 vulnerabilities` (`NPM_AUDIT_EXIT=0`) | **PASS** |
| **Auth / JWT / Outlet isolation** | Tested in `test_auth_integration`, `test_permissions_integration`, `test_regional_scoping`, `test_scoping_round2`, and `P71`–`P76` (`401`/`403` fail-closed) | **PASS** |
| **Suspended/Restricted/Retired agents** | Single gate (`is_agent_governance_allowed`) enforced in planner (`registry.py`), delegation (`manager.py`), and background runtime (`runtime.py`) | **PASS** |
| **No self-approval / self-governance** | Blocked (`HTTP 403`) for learning profiles (`P7.4`), governance requests (`P7.6`), and Phase 4.4 action approvals | **PASS** |
| **Critical-risk & kill-switch gates** | `CRITICAL` → `REJECT`; `EMERGENCY_STOP` & `APPROVAL_ONLY` block autonomy immediately; zero `PurchaseOrderDraft` shortcuts | **PASS** |
| **Learning profile safety** | Allowlisted advisory keys only; `FORBIDDEN_PROFILE_KEYS` hard-blocked (`HTTP 400`) | **PASS** |
| **Shared-context redaction & SSRF** | Verified in `test_phase7_3_collaboration`, `test_phase4_7_hardening` (11/11 on PG 18.4!) | **PASS** |
| **Duplicate execution / locking** | `idempotency_key` unique constraints + PG advisory locks + optimistic locking (`FOR UPDATE`) | **PASS** |
| **Audit-log integrity** | All P7.1–P7.6 audit tables mirror cleanly to `decision_audit_log` | **PASS** |
