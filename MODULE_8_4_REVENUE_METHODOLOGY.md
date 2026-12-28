# Module 8.4 — Revenue & Product-Mix Methodology

**Implementation:** [calculations.py](./backend/app/services/revenue_intelligence/calculations.py)  
**Precision:** Python `Decimal` with `ROUND_HALF_UP` to `2` decimal places.

---

## 1. Revenue Definitions
- **`net_sales`:** Sum of `sales.total_amount`.
- **`gross_sales`:** Sum of `sales.total_amount + sales.discount`.
- **`discounts`:** Sum of `sales.discount`.
- **`average_transaction_value`:** `net_sales / transaction_count` (null when `0` transactions).
- **`revenue_change_pct`:** `((current - previous) / previous) * 100` (null when `previous == 0`).
- **`revenue_volatility_cv_pct`:** Sample coefficient of variation over daily revenue totals (`null` when `< 2` days or `0` mean).

## 2. Pareto / ABC Classification & HHI Concentration
- Products are ranked descending by actual `net_sales`.
- **`A`:** Cumulative share `<= 80%` (or single top product when `share > 0`).
- **`B`:** Cumulative share `80%..95%`.
- **`C`:** Cumulative share `> 95%`.
- **HHI Concentration Index:** Sum of squared revenue shares (`HIGH >= 2500`, `MODERATE >= 1500`, `LOW < 1500`).
- Revenue classification **never** implies profitability unless verified `catalog_cost_basis` exists.

## 3. Seasonality & Period Boundaries
- UTC half-open window `[period_start 00:00:00Z, (period_end + 1d) 00:00:00Z)`.
- Prior window equals preceding `comparison_days`.
- Seasonality returns `insufficient_history` when `comparison_days < 90`.
