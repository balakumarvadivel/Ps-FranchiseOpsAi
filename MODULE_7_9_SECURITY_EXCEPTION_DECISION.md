# FranchiseOps AI — Module 7.9: Security Exception Decision Document

**Date:** 2026-12-27  
**Exception ID:** `SEC-EXC-2026-PILLOW-137940`  
**Advisory:** `CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`  
**Package:** `pillow==13.0.0` (transitive via `reportlab==4.2.2`)  
**Decision Status:** **`PENDING — AWAITING AUTHORIZED OWNER ACCEPTANCE`**  
**Suppression Status:** **UNSUPPRESSED** (`pip-audit -r requirements.txt` intentionally fails with exit code `1`)

---

## 1. Fresh Authoritative Advisory & PyPI Check (Executed 2026-12-27)

- **PyPI (`https://pypi.org/pypi/pillow/json`):** `PYPI_LATEST: 13.0.0`, `PYPI_13_RELEASES: ['13.0.0']`, `requires_python: >=3.11`. No patched `13.1.0` release is published.
- **OSV (`https://api.osv.dev/v1/vulns/GHSA-rr9w-vmjp-9cg9`):** `aliases: ['CVE-2026-137940']`, `modified: 2026-12-22T00:45:13.627279936Z`, `introduced: "0"`, `last_affected: "13.0.0"`.
- **ReportLab Compatibility & Usage:** `reportlab==4.2.2` declares Pillow as a runtime dependency; removing Pillow is unsafe without breaking PDF export packaging guarantees. Tabular PDF smoke test passed previously (`REPORTLAB_PDF_SMOKE=OK bytes= 1444`). Zero direct `PIL`, `Pillow`, or `ImageMath` imports exist in `backend/app/**/*.py`.

## 2. Exposure & Residual Risk Analysis

- **Vulnerability Condition:** Hardware divide exception (`INT32_MIN / -1` or `INT32_MIN % -1`) in Pillow `ImageMath` (`DIV_I` / `MOD_I`) on crafted mode-`I` TIFF images.
- **FranchiseOps AI Exposure:** **LOW (Not Directly Reachable).** Application does not decode untrusted TIFF uploads and never invokes `ImageMath`. ReportLab generates internal tabular reports only.
- **Residual Risk:** Transitive library remains at vulnerable version `13.0.0` until upstream publishes `pillow>=13.1.0`.

## 3. Compensating Controls

1. Maintain zero direct imports of `PIL` / `Pillow` / `ImageMath`.
2. Restrict `reportlab` usage strictly to tabular report generation (`report_service.py`).
3. Keep `pip-audit -r requirements.txt` **unsuppressed** in `.github/workflows/ci.yml` so the finding remains visible on every CI run.
4. Monitor PyPI weekly for `pillow>=13.1.0` (next scheduled review: **2027-01-05**).

## 4. Authorized Owner Sign-Off Block (Do NOT Fabricate)

- **Authorized Decision Maker:** Repository / Product Security Owner *(Pending)*
- **Decision:** `[ ] Accept Exception Temporarily`  /  `[ ] Hold Release Until Pillow >= 13.1.0`
- **Owner Name / Signature / Date:** `_______________________________`
- **Reassessment Date:** `2027-01-05`
