# Module 8.4 — Scenario Simulation Report

All Module 8.4 scenarios run via `POST /api/v1/revenue-intelligence/scenarios/simulate` and persist to `revenue_scenario_evaluations` (mirrored to existing `scenario_simulations` with `is_simulation_only=True`).

- **Supported types:** `price_change`, `volume_change`, `product_mix`, `promo_budget`, `inventory_availability`, `workforce_alignment`, `recovery_target`.
- **Safe input bounds:** `price_change_pct` within `[-50, 50]`, `volume_change_pct` within `[-100, 100]`, `mix_revenue_shift_pct` within `[-50, 50]`, `recovery_target_pct` within `[0, 100]`.
- **Sensitivity grid:** Evaluates `-10%`, `0%`, `+10%` illustrative volume shocks around simulated revenue.
- **Honesty rules:** No price elasticity or causal lift claimed. Margin computed **only** when `products.cost_price > 0` for all baseline sold items (`margin_basis="catalog_cost_basis"`); otherwise `margin_basis="unavailable"`.
- **Isolation guarantee:** Zero writes to `sales`, `products`, `inventory`, `employees`, `payroll`, or `marketing_campaigns`. Idempotent via `idempotency_key`.
