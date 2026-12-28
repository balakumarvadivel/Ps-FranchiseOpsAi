# Module 8.4 — Profitability Data Availability Matrix

Financial correctness takes precedence over displaying unsupported metrics. Revenue is **never** treated as profit, payroll is **never** treated as total operating expenses, and missing inputs are **never** replaced with `0`.

| Metric | Availability | Source Table / Column(s) | Exact Limitation |
| --- | --- | --- | --- |
| `gross_sales` | `available` | `sales.total_amount + sales.discount` | Reconstructed from recorded net + discount |
| `net_sales` | `available` | `sales.total_amount` | Excludes unrecorded refunds/returns/taxes |
| `discounts` | `available` | `sales.discount` | Line-level recorded discount |
| `gross_profit_catalog_basis` | `estimated_catalog_cost_basis` | `sales.total_amount - (sales.quantity * products.cost_price)` | Computed **only** when `cost_price > 0` for all sold items in scope; static catalog cost, **not** historical COGS |
| `historical_cogs` | **`unavailable`** | — | No cost snapshot column on `sales` |
| `contribution_margin` | **`unavailable`** | — | No variable vs fixed cost classification |
| `payroll_component` | `partial_expense_component` | `payroll.net_pay` | Labor component only — **not** total OpEx |
| `marketing_spend_component` | `partial_expense_component` | `marketing_campaigns.ad_cost` | Outlet-specific campaigns only (`NULL` excluded) |
| `operating_expenses` | **`unavailable`** | — | No GL expense table (rent, utilities, overhead) |
| `operating_profit` | **`unavailable`** | — | Requires historical COGS + full OpEx |
| `net_profit` | **`unavailable`** | — | Requires operating profit + taxes + other income/expense |
| `refunds_and_returns` | **`unavailable`** | — | No return/refund columns on `sales` |
| `cancelled_transactions` | **`unavailable`** | — | No transaction status column on `sales` |
| `taxes` | **`unavailable`** | — | No GST/VAT/tax columns on `sales` |
| `price_history` | `partial` | `sales.unit_price` | No catalog price-change ledger |
