import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { RefreshCw, TrendingUp, TrendingDown, HeartPulse, ShieldAlert, AlertTriangle, PackageSearch } from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { HealthGauge } from "../../components/common/HealthGauge";
import { AISummaryBanner } from "../../components/ai/AIInsightCard";
import { IntelligenceOperationsHub } from "../../components/ai/IntelligenceOperationsHub";
import { ProgressBar } from "../../components/common/ProgressBar";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, ErrorState, EmptyState } from "../../components/common/States";

import { aiService } from "../../services/aiService";
import { outletService } from "../../services/outletService";
import { compactCurrency, priorityTone } from "../../utils/formatters";

const DOMAINS = ["all", "sales", "inventory", "staff", "marketing", "audit"];

export default function IntelligenceEngine() {
  const [outletId, setOutletId] = useState("");
  const [domainFilter, setDomainFilter] = useState("all");

  const summaryQ = useQuery({ queryKey: ["ai", "executive-summary"], queryFn: aiService.executiveSummary });
  const outletsQ = useQuery({ queryKey: ["outlets", "list"], queryFn: () => outletService.list() });
  const rootCauseQ = useQuery({
    queryKey: ["ai", "root-cause", outletId],
    queryFn: () => aiService.rootCauseAnalysis(outletId),
    enabled: !!outletId,
  });
  const risksQ = useQuery({
    queryKey: ["ai", "risk-predictions", domainFilter],
    queryFn: () => aiService.riskPredictions(domainFilter === "all" ? {} : { domain: domainFilter }),
  });
  const demandQ = useQuery({
    queryKey: ["ai", "inventory-demand", outletId],
    queryFn: () => aiService.inventoryDemandForecast({ ...(outletId ? { outlet_id: Number(outletId) } : {}), horizon_days: 14 }),
  });

  const breakdownLabels = {
    sales_performance: "Sales Performance",
    inventory_availability: "Inventory Availability",
    staff_productivity: "Staff Productivity",
    audit_compliance: "Audit Compliance",
    profit_margin: "Profit Margin",
  };

  const refreshAll = () => {
    summaryQ.refetch();
    risksQ.refetch();
    demandQ.refetch();
    if (outletId) rootCauseQ.refetch();
  };

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="AI BRAIN · CROSS-DOMAIN"
        title="Franchise Intelligence Engine"
        subtitle="Connects signals across sales, inventory, workforce, marketing, and audits with explainable statistical scoring and forecasts."
        actions={
          <button
            onClick={refreshAll}
            aria-label="Refresh intelligence engine"
            className="p-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
          >
            <RefreshCw size={15} />
          </button>
        }
      />

      {summaryQ.isLoading ? <CardSkeleton /> : summaryQ.isError ? (
        <ErrorState message="Couldn't generate the executive summary." onRetry={summaryQ.refetch} />
      ) : (
        <AISummaryBanner
          text={summaryQ.data.summary}
          badges={[
            `Revenue: ${compactCurrency(summaryQ.data.total_revenue)}`,
            `Growth: ${summaryQ.data.revenue_growth_percent}%`,
            `Margin: ${summaryQ.data.profit_margin_percent ?? 0}%`,
            `Health: ${summaryQ.data.overall_health_score}/100`,
          ]}
        />
      )}

      {summaryQ.data && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
          <GlassCard className="p-5 flex flex-col items-center">
            <HealthGauge score={summaryQ.data.overall_health_score} label="Overall Business Health" />
          </GlassCard>
          <GlassCard className="p-5 flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-emerald-50 dark:bg-emerald-500/10 flex items-center justify-center shrink-0">
              <TrendingUp size={18} className="text-emerald-500" />
            </div>
            <div>
              <p className="text-[11px] text-slate-400">Best outlet</p>
              <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">{summaryQ.data.best_outlet.name}</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Health {summaryQ.data.best_outlet.health_score}/100 · Growth {summaryQ.data.best_outlet.growth_percent ?? 0}%
              </p>
            </div>
          </GlassCard>
          <GlassCard className="p-5 flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-rose-50 dark:bg-rose-500/10 flex items-center justify-center shrink-0">
              <TrendingDown size={18} className="text-rose-500" />
            </div>
            <div>
              <p className="text-[11px] text-slate-400">Needs attention</p>
              <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">{summaryQ.data.worst_outlet.name}</p>
              <p className="text-xs text-slate-500 dark:text-slate-400">Health {summaryQ.data.worst_outlet.health_score}/100</p>
            </div>
          </GlassCard>
        </div>
      )}

      <GlassCard className="p-5">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-4">
          <div>
            <div className="flex items-center gap-2">
              <ShieldAlert size={16} className="text-rose-500" />
              <h2 className="font-semibold text-slate-900 dark:text-white">Intelligent Risk Prediction Register</h2>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">Live risks detected across all modules, prioritized by severity with supporting facts</p>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {DOMAINS.map((d) => (
              <button
                key={d}
                onClick={() => setDomainFilter(d)}
                className={`px-2.5 py-1 rounded-lg text-xs font-medium capitalize border transition-all ${
                  domainFilter === d
                    ? "border-blue-300 bg-blue-50 text-blue-600 dark:bg-blue-500/10 dark:border-blue-500/30 dark:text-blue-400"
                    : "border-slate-200 dark:border-slate-700 text-slate-500 dark:text-slate-400"
                }`}
              >
                {d}
              </button>
            ))}
          </div>
        </div>

        {risksQ.isLoading ? <CardSkeleton /> : risksQ.isError ? (
          <ErrorState message="Couldn't load risk predictions." onRetry={risksQ.refetch} />
        ) : (risksQ.data || []).length === 0 ? (
          <EmptyState title="No active risks detected" subtitle="All monitored signals are within healthy thresholds." />
        ) : (
          <div className="space-y-2.5 max-h-[380px] overflow-y-auto pr-1">
            {risksQ.data.map((r, i) => (
              <div key={i} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex flex-wrap items-center gap-2 mb-1">
                      <StatusBadge label={r.severity} tone={priorityTone[r.severity] || "info"} />
                      <span className="text-[11px] uppercase tracking-wide text-slate-400">{r.domain}</span>
                      <span className="text-[11px] text-slate-500 dark:text-slate-400">· {r.outlet_name}</span>
                    </div>
                    <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{r.title}</p>
                    <p className="text-xs text-slate-500 dark:text-slate-400 mt-1"><span className="font-medium">Evidence:</span> {r.reason}</p>
                    <p className="text-xs text-blue-600 dark:text-blue-400 mt-1"><span className="font-medium">Suggested action:</span> {r.recommended_action}</p>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </GlassCard>

      <GlassCard className="p-5">
        <div className="flex items-center gap-2 mb-1">
          <HeartPulse size={16} className="text-blue-500" />
          <h2 className="font-semibold text-slate-900 dark:text-white">AI Root-Cause Analysis — per outlet</h2>
        </div>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Select an outlet to inspect its composite score breakdown and cross-agent root causes</p>

        <select
          value={outletId}
          onChange={(e) => setOutletId(e.target.value)}
          className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 mb-5"
        >
          <option value="">Select an outlet...</option>
          {(outletsQ.data || []).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select>

        {outletId && (
          rootCauseQ.isLoading ? <CardSkeleton /> : rootCauseQ.isError ? (
            <ErrorState message="Couldn't load root-cause analysis." onRetry={rootCauseQ.refetch} />
          ) : (
            <div className="space-y-5">
              <div className="grid grid-cols-1 md:grid-cols-2 gap-x-8 gap-y-3">
                {Object.entries(breakdownLabels).map(([key, label]) => {
                  const val = rootCauseQ.data.health_breakdown[key];
                  return (
                    <div key={key}>
                      <div className="flex items-center justify-between text-xs mb-1">
                        <span className="text-slate-500 dark:text-slate-400">{label}</span>
                        <span className="font-medium text-slate-700 dark:text-slate-200">{val}/100</span>
                      </div>
                      <ProgressBar pct={val} colorClass={val >= 75 ? "from-emerald-400 to-emerald-500" : val >= 50 ? "from-amber-400 to-amber-500" : "from-rose-400 to-rose-500"} />
                    </div>
                  );
                })}
              </div>

              <div className="pt-3 border-t border-slate-100 dark:border-slate-800">
                <p className="text-xs font-medium text-slate-500 dark:text-slate-400 mb-3">
                  Primary driver: <span className="text-slate-800 dark:text-slate-100">{rootCauseQ.data.primary_driver}</span>
                </p>
                {rootCauseQ.data.causes.length === 0 ? (
                  <p className="text-xs text-emerald-600 dark:text-emerald-400">No significant negative signals detected for this outlet.</p>
                ) : (
                  <div className="space-y-2.5">
                    {rootCauseQ.data.causes.map((c, idx) => (
                      <div key={idx} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 flex items-start gap-3">
                        <AlertTriangle size={15} className="text-amber-500 mt-0.5 shrink-0" />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{c.metric} ({c.score}/100)</p>
                            <StatusBadge label={c.severity} tone={priorityTone[c.severity] || "info"} />
                          </div>
                          <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{c.evidence}</p>
                          <p className="text-xs text-blue-600 dark:text-blue-400 mt-1">Action: {c.action}</p>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          )
        )}
      </GlassCard>

      <GlassCard className="p-5">
        <div className="flex items-center gap-2 mb-1">
          <PackageSearch size={16} className="text-purple-500" />
          <h2 className="font-semibold text-slate-900 dark:text-white">Inventory Demand Forecast (Next 14 Days)</h2>
          <span className="text-[10px] px-2 py-0.5 rounded-full bg-purple-50 dark:bg-purple-500/10 text-purple-600 dark:text-purple-400 font-medium">Forecast</span>
        </div>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Projected demand based on trailing 30-day sales history (linear trend / rolling average — not actuals)</p>
        {demandQ.isLoading ? <CardSkeleton /> : demandQ.isError ? (
          <ErrorState message="Couldn't load inventory demand forecast." onRetry={demandQ.refetch} />
        ) : (demandQ.data || []).length === 0 ? (
          <EmptyState title="No inventory records available to forecast" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs min-w-[700px]">
              <thead>
                <tr className="text-left text-[11px] uppercase tracking-wide text-slate-400 border-b border-slate-200 dark:border-slate-800">
                  <th className="py-2 pr-3 font-medium">Product</th>
                  <th className="py-2 pr-3 font-medium">Outlet</th>
                  <th className="py-2 pr-3 font-medium">Stock</th>
                  <th className="py-2 pr-3 font-medium">30d Actual</th>
                  <th className="py-2 pr-3 font-medium">14d Forecast</th>
                  <th className="py-2 pr-3 font-medium">Days Cover</th>
                  <th className="py-2 pr-3 font-medium">Reorder Qty</th>
                  <th className="py-2 pr-3 font-medium">Risk</th>
                  <th className="py-2 pr-3 font-medium">Confidence</th>
                </tr>
              </thead>
              <tbody>
                {demandQ.data.slice(0, 15).map((item) => (
                  <tr key={item.inventory_id} className="border-b border-slate-100 dark:border-slate-800/60">
                    <td className="py-2.5 pr-3 font-medium text-slate-800 dark:text-slate-100">{item.product_name}</td>
                    <td className="py-2.5 pr-3 text-slate-500 dark:text-slate-400">{item.outlet_name}</td>
                    <td className="py-2.5 pr-3 tabular-nums">{item.current_stock}</td>
                    <td className="py-2.5 pr-3 tabular-nums">{item.historical_units_sold}</td>
                    <td className="py-2.5 pr-3 tabular-nums font-medium text-purple-600 dark:text-purple-400">{item.predicted_demand}</td>
                    <td className="py-2.5 pr-3 tabular-nums">{item.days_of_cover != null ? `${item.days_of_cover}d` : "—"}</td>
                    <td className="py-2.5 pr-3 tabular-nums font-semibold">{item.recommended_reorder_qty}</td>
                    <td className="py-2.5 pr-3"><StatusBadge label={item.stockout_risk} tone={priorityTone[item.stockout_risk] || "info"} /></td>
                    <td className="py-2.5 pr-3 tabular-nums text-slate-400">{Math.round(item.confidence)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </GlassCard>

      <IntelligenceOperationsHub />
    </div>
  );
}
