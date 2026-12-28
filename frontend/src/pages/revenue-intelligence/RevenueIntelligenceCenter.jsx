import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  BarChart3,
  Compass,
  DollarSign,
  Lightbulb,
  Package,
  Play,
  Sliders,
  Store,
} from "lucide-react";
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
} from "recharts";
import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { KPICard } from "../../components/common/KPICard";
import { EmptyState, ErrorState, CardSkeleton } from "../../components/common/States";
import { StatusBadge } from "../../components/common/StatusBadge";
import { useToast } from "../../context/ToastContext";
import { revenueIntelligenceService } from "../../services/revenueIntelligenceService";
import { outletService } from "../../services/outletService";

const TABS = [
  { id: "overview", label: "Revenue Overview", icon: BarChart3 },
  { id: "outlets", label: "Outlet Performance", icon: Store },
  { id: "products", label: "Product Intelligence", icon: Package },
  { id: "profitability", label: "Profitability Analysis", icon: DollarSign },
  { id: "opportunities", label: "Opportunities", icon: Lightbulb },
  { id: "scenarios", label: "Scenario Simulator", icon: Sliders },
  { id: "strategic", label: "Strategic Integration", icon: Compass },
];

export default function RevenueIntelligenceCenter() {
  const toast = useToast();
  const qc = useQueryClient();

  const [activeTab, setActiveTab] = useState("overview");
  const [selectedRunId, setSelectedRunId] = useState(null);
  const [comparisonDays, setComparisonDays] = useState(30);
  const [selectedOutletId, setSelectedOutletId] = useState("");
  const [scenarioType, setScenarioType] = useState("price_change");
  const [scenarioName, setScenarioName] = useState("Price Sensitivity Check");
  const [pricePct, setPricePct] = useState(5);
  const [volPct, setVolPct] = useState(-2);

  const runsQuery = useQuery({
    queryKey: ["rev-runs"],
    queryFn: () => revenueIntelligenceService.listRuns({ limit: 25 }),
  });
  const outletsQuery = useQuery({
    queryKey: ["rev-outlets"],
    queryFn: () => outletService.list(),
  });

  const activeRunId = selectedRunId ?? runsQuery.data?.[0]?.id ?? null;
  const activeRun = runsQuery.data?.find((r) => r.id === activeRunId) ?? null;
  const activeOutletId = selectedOutletId ? Number(selectedOutletId) : outletsQuery.data?.[0]?.id ?? null;

  const oppsQuery = useQuery({
    queryKey: ["rev-opps", activeRunId],
    queryFn: () => revenueIntelligenceService.getOpportunities({ run_id: activeRunId }),
    enabled: Boolean(activeRunId) && activeTab === "opportunities",
  });
  const scenariosQuery = useQuery({
    queryKey: ["rev-scenarios"],
    queryFn: () => revenueIntelligenceService.listScenarios({ limit: 20 }),
    enabled: activeTab === "scenarios",
  });
  const stratQuery = useQuery({
    queryKey: ["rev-strat", activeRunId],
    queryFn: () => revenueIntelligenceService.getStrategicIntegration(activeRunId),
    enabled: Boolean(activeRunId) && activeTab === "strategic",
  });

  const createRunMutation = useMutation({
    mutationFn: () => revenueIntelligenceService.createRun({ comparison_days: comparisonDays }),
    onSuccess: (run) => {
      setSelectedRunId(run.id);
      qc.invalidateQueries({ queryKey: ["rev-runs"] });
      qc.invalidateQueries({ queryKey: ["rev-opps"] });
      toast.success("Revenue & profitability analysis completed.");
    },
  });

  const simMutation = useMutation({
    mutationFn: () => {
      if (!activeOutletId) throw new Error("Select an outlet first");
      return revenueIntelligenceService.simulateScenario({
        outlet_id: activeOutletId,
        scenario_type: scenarioType,
        scenario_name: scenarioName,
        inputs: { price_change_pct: Number(pricePct), volume_change_pct: Number(volPct) },
      });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["rev-scenarios"] });
      toast.success("Simulation-only revenue scenario recorded.");
    },
  });

  const summary = activeRun?.summary_json || {};
  const prof = activeRun?.profitability_json || {};

  return (
    <div className="space-y-6">
      <PageHeader
        title="Revenue & Profitability Intelligence"
        subtitle="Decimal-safe revenue analytics, ABC/Pareto mix, honest profitability availability, and simulation-only scenarios"
        actions={
          <div className="flex items-center gap-2">
            <select
              aria-label="Comparison window days"
              value={comparisonDays}
              onChange={(e) => setComparisonDays(Number(e.target.value))}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm"
            >
              <option value={14}>14 days</option>
              <option value={30}>30 days</option>
              <option value={90}>90 days</option>
            </select>
            <button
              onClick={() => createRunMutation.mutate()}
              disabled={createRunMutation.isPending}
              className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-blue-600 to-purple-600 px-4 py-2 text-sm font-medium text-white shadow-md hover:opacity-95 disabled:opacity-60"
            >
              <Play size={15} />
              {createRunMutation.isPending ? "Analyzing..." : "Run Analysis"}
            </button>
          </div>
        }
      />

      <div className="flex flex-wrap gap-2 border-b border-slate-200 dark:border-slate-800 pb-2">
        {TABS.map((t) => {
          const Icon = t.icon;
          const active = activeTab === t.id;
          return (
            <button
              key={t.id}
              onClick={() => setActiveTab(t.id)}
              className={`inline-flex items-center gap-2 rounded-xl px-3 py-2 text-xs sm:text-sm font-medium transition ${
                active ? "bg-blue-600 text-white shadow-sm" : "text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              }`}
            >
              <Icon size={14} /> {t.label}
            </button>
          );
        })}
      </div>

      {runsQuery.isLoading && <CardSkeleton />}
      {runsQuery.isError && <ErrorState message="Failed to load revenue analyses." onRetry={() => runsQuery.refetch()} />}

      {/* 1. OVERVIEW */}
      {activeTab === "overview" && !runsQuery.isLoading && !runsQuery.isError && (
        <div className="space-y-6">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <KPICard label="Net Sales" value={(summary.net_sales ?? 0).toLocaleString()} icon={DollarSign} color="#2563eb" aiNote={`Gross: ${(summary.gross_sales ?? 0).toLocaleString()}`} />
            <KPICard label="Transactions" value={summary.transactions ?? 0} icon={BarChart3} color="#7c3aed" aiNote={`ATV: ${summary.average_transaction_value ?? "N/A"}`} />
            <KPICard label="Period Change" value={summary.revenue_change_pct != null ? `${summary.revenue_change_pct}%` : "N/A"} icon={Store} color="#16a34a" aiNote={`${activeRun?.comparison_days ?? comparisonDays}d vs prior`} />
            <KPICard label="Operating / Net Profit" value="Unavailable" icon={AlertTriangle} color="#d97706" aiNote="No GL OpEx / taxes" />
          </div>
          {!activeRun ? (
            <EmptyState title="No revenue analysis runs yet" subtitle="Click 'Run Analysis' to compute decimal-safe revenue metrics and data availability." />
          ) : (
            <GlassCard className="p-4 border-amber-200 dark:border-amber-500/30 text-xs text-amber-800 dark:text-amber-200">
              <ul className="list-disc ml-4 space-y-0.5">
                {(activeRun.limitations_json || []).map((l, i) => <li key={i}>{l}</li>)}
              </ul>
            </GlassCard>
          )}
        </div>
      )}

      {/* 2. OUTLET PERFORMANCE */}
      {activeTab === "outlets" && (
        <GlassCard className="p-5 overflow-x-auto">
          {!activeRun ? (
            <EmptyState title="Run an analysis first" subtitle="Outlet revenue rankings and volatility will appear here." />
          ) : (
            <div className="space-y-4">
              <div className="h-60">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={activeRun.outlet_metrics_json}>
                    <CartesianGrid strokeDasharray="3 3" opacity={0.2} />
                    <XAxis dataKey="outlet_name" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} />
                    <Tooltip />
                    <Legend />
                    <Bar dataKey="net_sales" name="Net Sales" fill="#2563eb" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="previous_net_sales" name="Prior Period" fill="#94a3b8" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-200 dark:border-slate-800 text-left text-xs uppercase text-slate-500">
                    <th className="py-2 pr-3">Outlet</th>
                    <th className="py-2 pr-3">Net Sales</th>
                    <th className="py-2 pr-3">Change %</th>
                    <th className="py-2 pr-3">Txns / Units</th>
                    <th className="py-2 pr-3">Margin Basis</th>
                    <th className="py-2">M8.1 Tier</th>
                  </tr>
                </thead>
                <tbody>
                  {activeRun.outlet_metrics_json.map((o) => (
                    <tr key={o.outlet_id} className="border-b border-slate-100 dark:border-slate-800/60">
                      <td className="py-2 pr-3 font-medium">{o.outlet_name} ({o.outlet_code})</td>
                      <td className="py-2 pr-3">{o.net_sales.toLocaleString()}</td>
                      <td className="py-2 pr-3">{o.revenue_change_pct != null ? `${o.revenue_change_pct}%` : "N/A"}</td>
                      <td className="py-2 pr-3">{o.transactions} / {o.units_sold}</td>
                      <td className="py-2 pr-3 text-xs">{o.margin_basis}</td>
                      <td className="py-2">{o.benchmark_tier || "N/A"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </GlassCard>
      )}

      {/* 3. PRODUCT INTELLIGENCE */}
      {activeTab === "products" && (
        <GlassCard className="p-5 overflow-x-auto">
          {!activeRun || activeRun.product_mix_json.length === 0 ? (
            <EmptyState title="No product sales in period" subtitle="ABC / Pareto mix classification appears when recorded sales exist." />
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-left text-xs uppercase text-slate-500">
                  <th className="py-2 pr-3">Product</th>
                  <th className="py-2 pr-3">ABC</th>
                  <th className="py-2 pr-3">Group</th>
                  <th className="py-2 pr-3">Net Sales</th>
                  <th className="py-2 pr-3">Share %</th>
                  <th className="py-2">Gross Margin (Catalog)</th>
                </tr>
              </thead>
              <tbody>
                {activeRun.product_mix_json.map((p) => (
                  <tr key={p.product_id} className="border-b border-slate-100 dark:border-slate-800/60">
                    <td className="py-2 pr-3 font-medium">{p.name} ({p.sku})</td>
                    <td className="py-2 pr-3"><StatusBadge label={p.abc_class} tone={p.abc_class === "A" ? "success" : p.abc_class === "B" ? "info" : "neutral"} /></td>
                    <td className="py-2 pr-3 text-xs">{p.performance_group}</td>
                    <td className="py-2 pr-3">{p.net_sales.toLocaleString()}</td>
                    <td className="py-2 pr-3">{p.revenue_share_pct}%</td>
                    <td className="py-2 text-xs">{p.gross_margin_pct_catalog_basis != null ? `${p.gross_margin_pct_catalog_basis}% (catalog)` : "Unavailable"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </GlassCard>
      )}

      {/* 4. PROFITABILITY ANALYSIS */}
      {activeTab === "profitability" && (
        <GlassCard className="p-5 space-y-4 text-xs">
          <h3 className="text-sm font-semibold">Profitability Breakdown & Data Availability</h3>
          {!activeRun ? (
            <EmptyState title="No analysis run selected" subtitle="Run an analysis to inspect exact profitability availability." />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                <div className="uppercase text-slate-500">Gross Profit (Catalog Cost Basis)</div>
                <div className="text-base font-bold">{prof.gross_profit?.status === "estimated_catalog_cost_basis" ? prof.gross_profit.value : "Unavailable"}</div>
                <div className="text-slate-500">{prof.gross_profit?.note || prof.gross_profit?.reason}</div>
              </div>
              <div className="rounded-xl border border-amber-200 dark:border-amber-500/30 bg-amber-50/50 dark:bg-amber-500/10 p-3">
                <div className="uppercase text-amber-700 dark:text-amber-300">Operating Profit</div>
                <div className="text-base font-bold">Unavailable</div>
                <div className="text-amber-700 dark:text-amber-200">{prof.operating_profit?.reason}</div>
              </div>
              <div className="rounded-xl border border-amber-200 dark:border-amber-500/30 bg-amber-50/50 dark:bg-amber-500/10 p-3">
                <div className="uppercase text-amber-700 dark:text-amber-300">Net Profit</div>
                <div className="text-base font-bold">Unavailable</div>
                <div className="text-amber-700 dark:text-amber-200">{prof.net_profit?.reason}</div>
              </div>
              <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                <div className="uppercase text-slate-500">Contribution Margin</div>
                <div className="text-base font-bold">Unavailable</div>
                <div className="text-slate-500">{prof.contribution_margin?.reason}</div>
              </div>
            </div>
          )}
        </GlassCard>
      )}

      {/* 5. OPPORTUNITIES */}
      {activeTab === "opportunities" && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
          {(oppsQuery.data || []).length === 0 ? (
            <EmptyState title="No revenue opportunities detected" subtitle="Run an analysis to evaluate declines, concentration, and stockout risks." />
          ) : (
            oppsQuery.data.map((o) => (
              <GlassCard key={o.id} className="p-4 space-y-1.5">
                <div className="flex justify-between">
                  <span className="uppercase font-medium text-slate-500">{o.category}</span>
                  <StatusBadge label={`${o.priority} (${o.priority_score})`} tone={o.priority === "high" ? "danger" : "warning"} />
                </div>
                <div className="text-sm font-semibold">{o.title}</div>
                <p className="text-slate-500">{o.uncertainty_note}</p>
              </GlassCard>
            ))
          )}
        </div>
      )}

      {/* 6. SCENARIO SIMULATOR */}
      {activeTab === "scenarios" && (
        <div className="space-y-4">
          <GlassCard className="p-5 space-y-3">
            <div className="text-xs rounded-xl bg-blue-50 dark:bg-blue-500/10 text-blue-700 dark:text-blue-200 px-3 py-2">
              Simulation-only — zero mutations to sales, products, inventory, employees, payroll, or campaigns.
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-5 gap-3">
              <select value={activeOutletId ?? ""} onChange={(e) => setSelectedOutletId(e.target.value)} className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm">
                {(outletsQuery.data || []).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
              </select>
              <select value={scenarioType} onChange={(e) => setScenarioType(e.target.value)} className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm">
                <option value="price_change">Price Change</option>
                <option value="volume_change">Volume Change</option>
                <option value="product_mix">Product Mix</option>
                <option value="recovery_target">Recovery Target</option>
              </select>
              <input value={scenarioName} onChange={(e) => setScenarioName(e.target.value)} className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm" />
              <input type="number" value={pricePct} onChange={(e) => setPricePct(e.target.value)} placeholder="Price Δ %" className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm" />
              <input type="number" value={volPct} onChange={(e) => setVolPct(e.target.value)} placeholder="Volume Δ %" className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm" />
            </div>
            <button
              onClick={() => simMutation.mutate()}
              disabled={simMutation.isPending || !activeOutletId}
              className="rounded-xl bg-blue-600 px-4 py-2 text-sm font-medium text-white"
            >
              {simMutation.isPending ? "Simulating..." : "Run Revenue Simulation"}
            </button>
          </GlassCard>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
            {(scenariosQuery.data || []).map((s) => (
              <GlassCard key={s.id} className="p-4 space-y-1.5">
                <div className="flex justify-between">
                  <span className="font-semibold text-sm">{s.scenario_name}</span>
                  <StatusBadge label="SIMULATION ONLY" tone="info" />
                </div>
                <div>Margin basis: <strong>{s.margin_basis}</strong></div>
                <pre className="whitespace-pre-wrap rounded-lg bg-slate-50 dark:bg-slate-800/50 p-2">{JSON.stringify({ baseline: s.baseline_metrics_json, simulated: s.simulated_metrics_json }, null, 1)}</pre>
              </GlassCard>
            ))}
          </div>
        </div>
      )}

      {/* 7. STRATEGIC INTEGRATION */}
      {activeTab === "strategic" && (
        <GlassCard className="p-5 space-y-3 text-sm">
          <h3 className="font-semibold">Module 8.1–8.3 Cross-Module Integration</h3>
          {!stratQuery.data ? (
            <EmptyState title="Run an analysis first" subtitle="Cross-module benchmark, optimization, and strategic planning links appear here." />
          ) : (
            <div className="space-y-2 text-xs">
              <div>M8.1 Benchmark Run ID: <strong>{stratQuery.data.benchmark_run_id ?? "None in scope"}</strong></div>
              <div>M8.2 Optimization Run ID: <strong>{stratQuery.data.optimization_run_id ?? "None in scope"}</strong></div>
              <div>M8.3 Strategic Planning Run ID: <strong>{stratQuery.data.strategic_planning_run_id ?? "None in scope"}</strong></div>
              <div>Recommended Objective: <strong>{stratQuery.data.recommended_strategic_objective}</strong></div>
              <Link to="/app/strategic-planning" className="inline-block mt-2 rounded-lg bg-blue-600 px-3 py-1.5 text-white font-medium">
                Open Strategic Planning Center
              </Link>
            </div>
          )}
        </GlassCard>
      )}
    </div>
  );
}
