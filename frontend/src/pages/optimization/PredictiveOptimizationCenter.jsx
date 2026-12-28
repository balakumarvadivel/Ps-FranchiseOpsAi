import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Lightbulb,
  Network,
  Play,
  ShieldCheck,
  Sliders,
  TrendingUp,
  Users,
} from "lucide-react";
import {
  ResponsiveContainer,
  AreaChart,
  Area,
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
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { optimizationService } from "../../services/optimizationService";
import { outletService } from "../../services/outletService";

const TABS = [
  { id: "overview", label: "Overview", icon: BarChart3 },
  { id: "sales_inv", label: "Sales & Inventory", icon: TrendingUp },
  { id: "workforce", label: "Workforce & Risk", icon: Users },
  { id: "opportunities", label: "Opportunities", icon: Lightbulb },
  { id: "simulation", label: "What-If Simulation", icon: Sliders },
  { id: "governance", label: "Model Governance", icon: ShieldCheck },
];

const RISK_TONE = {
  CRITICAL: "danger",
  HIGH: "danger",
  MEDIUM: "warning",
  LOW: "success",
  UNKNOWN: "neutral",
};

const PRIO_TONE = {
  high: "danger",
  medium: "warning",
  low: "info",
};

export default function PredictiveOptimizationCenter() {
  const { user } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const canAct = ["admin", "regional_manager"].includes(user?.role);

  const [activeTab, setActiveTab] = useState("overview");
  const [selectedRunId, setSelectedRunId] = useState(null);
  const [horizonDays, setHorizonDays] = useState(14);
  const [selectedOutletId, setSelectedOutletId] = useState("");
  const [simType, setSimType] = useState("workforce");
  const [simName, setSimName] = useState("Baseline Stress Test");
  const [simParamA, setSimParamA] = useState(1);
  const [simParamB, setSimParamB] = useState(90);

  const overviewQuery = useQuery({
    queryKey: ["opt-overview"],
    queryFn: () => optimizationService.getOverview(),
  });

  const runsQuery = useQuery({
    queryKey: ["opt-runs"],
    queryFn: () => optimizationService.listRuns({ limit: 25 }),
  });

  const outletsQuery = useQuery({
    queryKey: ["opt-outlets"],
    queryFn: () => outletService.list(),
  });

  const activeRunId = selectedRunId ?? runsQuery.data?.[0]?.id ?? null;
  const activeOutletId = selectedOutletId ? Number(selectedOutletId) : outletsQuery.data?.[0]?.id ?? null;

  const runDetailQuery = useQuery({
    queryKey: ["opt-run", activeRunId],
    queryFn: () => optimizationService.getRun(activeRunId),
    enabled: Boolean(activeRunId),
  });

  const workforceQuery = useQuery({
    queryKey: ["opt-wf", activeOutletId, horizonDays],
    queryFn: () => optimizationService.getWorkforceForecast(activeOutletId, { lookback_days: 30, horizon_days: horizonDays }),
    enabled: Boolean(activeOutletId) && activeTab === "workforce",
  });

  const riskQuery = useQuery({
    queryKey: ["opt-risk", activeOutletId],
    queryFn: () => optimizationService.getOutletRisk(activeOutletId, { lookback_days: 30 }),
    enabled: Boolean(activeOutletId) && activeTab === "workforce",
  });

  const scenariosQuery = useQuery({
    queryKey: ["opt-scenarios"],
    queryFn: () => optimizationService.listScenarios({ limit: 20 }),
    enabled: activeTab === "simulation",
  });

  const governanceQuery = useQuery({
    queryKey: ["opt-governance"],
    queryFn: () => optimizationService.getGovernance(),
    enabled: activeTab === "governance",
  });

  const createRunMutation = useMutation({
    mutationFn: () => optimizationService.createRun({ horizon_days: horizonDays, lookback_days: 30 }),
    onSuccess: (data) => {
      setSelectedRunId(data.id);
      qc.invalidateQueries({ queryKey: ["opt-runs"] });
      qc.invalidateQueries({ queryKey: ["opt-overview"] });
      qc.setQueryData(["opt-run", data.id], data);
      toast.success(`Optimization assessment completed across ${data.outlet_count} outlet(s).`);
    },
  });

  const materializeMutation = useMutation({
    mutationFn: (runId) => optimizationService.materializeRecommendations(runId),
    onSuccess: (res) => {
      toast.success(`Materialized ${res.created_ids.length} new, ${res.reused_ids.length} existing recommendation(s).`);
    },
  });

  const orchestrateMutation = useMutation({
    mutationFn: (runId) => optimizationService.triggerOrchestration(runId),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["opt-run", activeRunId] });
      toast.success(`Module 7 orchestration ${res.orchestration_run_uid} (${res.orchestration_status}).`);
    },
  });

  const simulateMutation = useMutation({
    mutationFn: () => {
      if (!activeOutletId) throw new Error("Select an outlet first");
      const inputs =
        simType === "workforce"
          ? { headcount_delta: Number(simParamA), attendance_target_pct: Number(simParamB) }
          : simType === "inventory_reorder"
          ? { stock_adjustment_qty: Number(simParamA), reorder_threshold_delta_pct: Number(simParamB) }
          : { budget_multiplier: Number(simParamA) };
      return optimizationService.simulateScenario({
        outlet_id: activeOutletId,
        scenario_type: simType,
        scenario_name: simName,
        inputs,
      });
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["opt-scenarios"] });
      toast.success("Isolated simulation completed (zero production data modified).");
    },
  });

  const wfChartData = useMemo(() => {
    const wf = workforceQuery.data;
    if (!wf) return [];
    const obs = (wf.observed_history || []).map((p) => ({
      date: p.date.slice(5),
      Observed: p.attendance_rate_pct,
      Predicted: null,
      Low: null,
      High: null,
    }));
    const pred = (wf.forecast_points || []).map((p) => ({
      date: p.date.slice(5),
      Observed: null,
      Predicted: p.predicted_attendance_pct,
      Low: p.lower_bound_pct,
      High: p.upper_bound_pct,
    }));
    return [...obs, ...pred];
  }, [workforceQuery.data]);

  const detail = runDetailQuery.data;
  const riskChartData = useMemo(() => {
    return (detail?.outlet_assessments_json || []).map((a) => ({
      name: a.outlet_name,
      Risk: a.operational_risk?.composite_risk_score ?? 0,
      Completeness: a.operational_risk?.data_completeness ?? 0,
    }));
  }, [detail]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Predictive Business Optimization"
        subtitle="Advisory forecasts, operational risk prediction, isolated what-if simulation, and Module 5/7/8.1 integration"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Forecast horizon days"
              value={horizonDays}
              onChange={(e) => setHorizonDays(Number(e.target.value))}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm"
            >
              <option value={7}>7-day horizon</option>
              <option value={14}>14-day horizon</option>
              <option value={30}>30-day horizon</option>
            </select>
            <button
              onClick={() => createRunMutation.mutate()}
              disabled={createRunMutation.isPending}
              className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-blue-600 to-purple-600 px-4 py-2 text-sm font-medium text-white shadow-md hover:opacity-95 disabled:opacity-60"
            >
              <Play size={15} />
              {createRunMutation.isPending ? "Running..." : "Run Optimization"}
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
              className={`inline-flex items-center gap-2 rounded-xl px-3.5 py-2 text-sm font-medium transition ${
                active
                  ? "bg-blue-600 text-white shadow-sm"
                  : "text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              }`}
            >
              <Icon size={15} /> {t.label}
            </button>
          );
        })}
      </div>

      {runsQuery.isLoading && <CardSkeleton />}
      {runsQuery.isError && <ErrorState message="Failed to load optimization assessments." onRetry={() => runsQuery.refetch()} />}

      {/* OVERVIEW */}
      {activeTab === "overview" && !runsQuery.isLoading && !runsQuery.isError && (
        <div className="space-y-6">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <KPICard label="Outlets Assessed" value={detail?.outlet_count ?? 0} icon={Activity} color="#2563eb" aiNote={`Scope: ${detail?.scope_type ?? "none"}`} />
            <KPICard label="High/Critical Risk" value={detail?.high_risk_count ?? 0} icon={AlertTriangle} color="#dc2626" aiNote="Composite signal score" />
            <KPICard label="Opportunities" value={detail?.opportunity_count ?? 0} icon={Lightbulb} color="#d97706" aiNote="Strictly advisory" />
            <KPICard
              label="Active Drift Alerts"
              value={overviewQuery.data?.active_drift_count ?? 0}
              icon={ShieldCheck}
              color="#7c3aed"
              aiNote={`Avg completeness ${detail?.data_completeness_avg ?? 0}%`}
            />
          </div>

          {!detail ? (
            <EmptyState
              title="No optimization assessments yet"
              subtitle="Click 'Run Optimization' to synthesize Module 5 forecasts, workforce predictions, operational risks, and Module 8.1 benchmarks."
            />
          ) : (
            <>
              <GlassCard className="p-4 border-amber-200 dark:border-amber-500/30 text-xs text-amber-800 dark:text-amber-200">
                <ul className="list-disc ml-4 space-y-0.5">
                  {(detail.limitations_json || []).map((l, i) => (
                    <li key={i}>{l}</li>
                  ))}
                </ul>
              </GlassCard>

              <GlassCard className="p-5 overflow-x-auto">
                <h3 className="text-sm font-semibold mb-3">Cross-Outlet Predictive Risk & Forecast Coverage</h3>
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-slate-200 dark:border-slate-800 text-left text-xs uppercase text-slate-500">
                      <th className="py-2 pr-3">Outlet</th>
                      <th className="py-2 pr-3">Risk Level</th>
                      <th className="py-2 pr-3">Risk Score</th>
                      <th className="py-2 pr-3">Completeness</th>
                      <th className="py-2 pr-3">Sales Forecast</th>
                      <th className="py-2 pr-3">Workforce</th>
                      <th className="py-2">M8.1 Tier</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.outlet_assessments_json.map((a) => (
                      <tr key={a.outlet_id} className="border-b border-slate-100 dark:border-slate-800/60">
                        <td className="py-2.5 pr-3">
                          <div className="font-medium">{a.outlet_name}</div>
                          <div className="text-xs text-slate-500">{a.outlet_code} · {a.region}</div>
                        </td>
                        <td className="py-2.5 pr-3">
                          <StatusBadge label={a.operational_risk.risk_level} tone={RISK_TONE[a.operational_risk.risk_level] || "neutral"} />
                        </td>
                        <td className="py-2.5 pr-3 font-semibold">{a.operational_risk.composite_risk_score ?? "—"}</td>
                        <td className="py-2.5 pr-3">{a.operational_risk.data_completeness}%</td>
                        <td className="py-2.5 pr-3">{a.sales_outlook.availability}</td>
                        <td className="py-2.5 pr-3">{a.workforce_forecast.status}</td>
                        <td className="py-2.5">{a.benchmark?.tier || "N/A"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </GlassCard>

              {riskChartData.length > 0 && (
                <GlassCard className="p-5">
                  <h3 className="text-sm font-semibold mb-3">Predicted Operational Risk vs Data Completeness</h3>
                  <div className="h-64">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={riskChartData}>
                        <CartesianGrid strokeDasharray="3 3" opacity={0.2} />
                        <XAxis dataKey="name" tick={{ fontSize: 12 }} />
                        <YAxis domain={[0, 100]} tick={{ fontSize: 12 }} />
                        <Tooltip />
                        <Legend />
                        <Bar dataKey="Risk" fill="#dc2626" radius={[4, 4, 0, 0]} />
                        <Bar dataKey="Completeness" fill="#2563eb" radius={[4, 4, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </GlassCard>
              )}
            </>
          )}
        </div>
      )}

      {/* SALES & INVENTORY */}
      {activeTab === "sales_inv" && (
        <GlassCard className="p-5 overflow-x-auto">
          {!detail ? (
            <EmptyState title="No assessment selected" subtitle="Run an optimization assessment to inspect Module 5 sales & inventory outlooks." />
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-left text-xs uppercase text-slate-500">
                  <th className="py-2 pr-3">Outlet</th>
                  <th className="py-2 pr-3">Sales Model</th>
                  <th className="py-2 pr-3">Total Predicted Sales</th>
                  <th className="py-2 pr-3">Inventory Risk SKUs</th>
                  <th className="py-2">Marketing Outlook</th>
                </tr>
              </thead>
              <tbody>
                {detail.outlet_assessments_json.map((a) => (
                  <tr key={a.outlet_id} className="border-b border-slate-100 dark:border-slate-800/60">
                    <td className="py-2.5 pr-3 font-medium">{a.outlet_name}</td>
                    <td className="py-2.5 pr-3 text-xs">{a.sales_outlook.model_name || a.sales_outlook.reason || "unavailable"}</td>
                    <td className="py-2.5 pr-3">{a.sales_outlook.total_predicted_sales != null ? a.sales_outlook.total_predicted_sales.toLocaleString() : "Unavailable"}</td>
                    <td className="py-2.5 pr-3">
                      {a.inventory_risk.availability === "available"
                        ? `${a.inventory_risk.critical_or_high} critical/high (${a.inventory_risk.total} total)`
                        : "Unavailable"}
                    </td>
                    <td className="py-2.5 text-xs">
                      {a.marketing_outlook.availability === "available"
                        ? `ROI ${a.marketing_outlook.blended_roi_pct}% (${a.marketing_outlook.campaign_count} campaigns)`
                        : `Unavailable (${a.marketing_outlook.reason})`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </GlassCard>
      )}

      {/* WORKFORCE & RISK */}
      {activeTab === "workforce" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-3">
            <label className="text-xs font-medium uppercase text-slate-500">Outlet:</label>
            <select
              aria-label="Select outlet for workforce forecast"
              value={activeOutletId ?? ""}
              onChange={(e) => setSelectedOutletId(e.target.value)}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5 text-sm"
            >
              {(outletsQuery.data || []).map((o) => (
                <option key={o.id} value={o.id}>{o.name} ({o.code})</option>
              ))}
            </select>
          </div>
          {workforceQuery.isLoading ? (
            <CardSkeleton />
          ) : workforceQuery.isError ? (
            <ErrorState message="Failed to load workforce forecast." onRetry={() => workforceQuery.refetch()} />
          ) : workforceQuery.data ? (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <GlassCard className="p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold">Attendance Forecast (Observed vs Predicted)</h3>
                  <StatusBadge label={workforceQuery.data.status} tone={workforceQuery.data.status === "forecasted" ? "success" : "warning"} />
                </div>
                {wfChartData.length === 0 ? (
                  <EmptyState title="Insufficient attendance history" subtitle={workforceQuery.data.reason} />
                ) : (
                  <div className="h-64">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={wfChartData}>
                        <CartesianGrid strokeDasharray="3 3" opacity={0.2} />
                        <XAxis dataKey="date" tick={{ fontSize: 11 }} />
                        <YAxis domain={[0, 100]} tick={{ fontSize: 11 }} />
                        <Tooltip />
                        <Legend />
                        <Area type="monotone" dataKey="Observed" stroke="#2563eb" fill="#2563eb33" />
                        <Area type="monotone" dataKey="Predicted" stroke="#7c3aed" fill="#7c3aed33" />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                )}
                {workforceQuery.data.backtest?.ses_metrics && (
                  <div className="text-xs text-slate-600 dark:text-slate-400">
                    Backtest ({workforceQuery.data.selected_model}): MAE{" "}
                    <strong>{workforceQuery.data.backtest.ses_metrics.mae}</strong> vs naive{" "}
                    <strong>{workforceQuery.data.backtest.baseline_metrics.mae}</strong>
                  </div>
                )}
              </GlassCard>

              <GlassCard className="p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold">Composite Operational Risk Breakdown</h3>
                  {riskQuery.data && (
                    <StatusBadge label={`${riskQuery.data.risk_level} (${riskQuery.data.composite_risk_score ?? "—"})`} tone={RISK_TONE[riskQuery.data.risk_level] || "neutral"} />
                  )}
                </div>
                <div className="space-y-2 text-xs">
                  {(riskQuery.data?.signals || []).map((s) => (
                    <div key={s.signal} className="rounded-xl bg-slate-50 dark:bg-slate-800/50 p-3 flex justify-between gap-3">
                      <div>
                        <div className="font-medium">{s.signal.replaceAll("_", " ")}</div>
                        <div className="text-slate-500">{s.evidence || s.reason}</div>
                      </div>
                      <div className="font-semibold shrink-0">{s.risk_score != null ? `${s.risk_score}/100` : "N/A"}</div>
                    </div>
                  ))}
                </div>
              </GlassCard>
            </div>
          ) : null}
        </div>
      )}

      {/* OPPORTUNITIES */}
      {activeTab === "opportunities" && (
        <div className="space-y-4">
          {detail && canAct && (
            <div className="flex flex-wrap gap-2">
              <button
                onClick={() => materializeMutation.mutate(detail.id)}
                disabled={materializeMutation.isPending || detail.opportunity_count === 0}
                className="rounded-xl bg-blue-600 px-3.5 py-2 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-50"
              >
                Materialize to M5 Recommendations
              </button>
              <button
                onClick={() => orchestrateMutation.mutate(detail.id)}
                disabled={orchestrateMutation.isPending}
                className="inline-flex items-center gap-1.5 rounded-xl border border-purple-300 bg-purple-50 dark:bg-purple-500/10 px-3.5 py-2 text-xs font-medium text-purple-700 dark:text-purple-300"
              >
                <Network size={14} /> Launch M7 Orchestration
              </button>
            </div>
          )}
          {!detail || detail.opportunities_json.length === 0 ? (
            <EmptyState title="No optimization opportunities detected" subtitle="Run an optimization assessment or verify outlet data coverage." />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {detail.opportunities_json.map((o) => (
                <GlassCard key={o.opportunity_key} className="p-4 space-y-2 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="uppercase font-medium text-slate-500">{o.category} · {o.outlet_name}</span>
                    <StatusBadge label={`${o.priority} (${o.priority_score})`} tone={PRIO_TONE[o.priority] || "info"} />
                  </div>
                  <h4 className="text-sm font-semibold">{o.title}</h4>
                  <p className="text-slate-600 dark:text-slate-400">{o.proposed_intervention}</p>
                  <p className="text-slate-500"><strong>Uncertainty:</strong> {o.uncertainty_note}</p>
                  <p className="text-slate-500"><strong>Expires:</strong> {o.expires_at} · Risk class: {o.risk_class}</p>
                </GlassCard>
              ))}
            </div>
          )}
        </div>
      )}

      {/* WHAT-IF SIMULATION */}
      {activeTab === "simulation" && (
        <div className="space-y-4">
          <GlassCard className="p-5 space-y-4">
            <div className="text-xs rounded-xl bg-blue-50 dark:bg-blue-500/10 text-blue-700 dark:text-blue-200 px-3 py-2">
              Strictly isolated simulation — persisted to existing <code>scenario_simulations</code> with <code>is_simulation_only=true</code>. Zero production records modified.
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
              <select value={activeOutletId ?? ""} onChange={(e) => setSelectedOutletId(e.target.value)} className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm">
                {(outletsQuery.data || []).map((o) => (
                  <option key={o.id} value={o.id}>{o.name}</option>
                ))}
              </select>
              <select value={simType} onChange={(e) => setSimType(e.target.value)} className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm">
                <option value="workforce">Workforce</option>
                <option value="inventory_reorder">Inventory Reorder</option>
                <option value="campaign_budget">Campaign Budget</option>
              </select>
              <input value={simName} onChange={(e) => setSimName(e.target.value)} placeholder="Scenario name" className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm" />
              <input type="number" value={simParamA} onChange={(e) => setSimParamA(e.target.value)} placeholder={simType === "workforce" ? "Headcount Δ" : simType === "inventory_reorder" ? "Stock adj qty" : "Budget mult"} className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm" />
              <input type="number" value={simParamB} onChange={(e) => setSimParamB(e.target.value)} disabled={simType === "campaign_budget"} placeholder={simType === "workforce" ? "Attendance %" : "Reorder Δ %"} className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm disabled:opacity-40" />
            </div>
            <button
              onClick={() => simulateMutation.mutate()}
              disabled={simulateMutation.isPending || !activeOutletId}
              className="rounded-xl bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            >
              {simulateMutation.isPending ? "Simulating..." : "Run Isolated Simulation"}
            </button>
          </GlassCard>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {(scenariosQuery.data || []).map((s) => (
              <GlassCard key={s.id} className="p-4 space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-sm">{s.scenario_name}</span>
                  <StatusBadge label={s.scenario_type} tone="info" />
                </div>
                <div className="grid grid-cols-2 gap-2 pt-1">
                  <div className="rounded-lg bg-slate-50 dark:bg-slate-800/50 p-2">
                    <div className="text-[10px] uppercase text-slate-500">Baseline</div>
                    <pre className="whitespace-pre-wrap text-[11px]">{JSON.stringify(s.baseline_metrics_json, null, 1)}</pre>
                  </div>
                  <div className="rounded-lg bg-blue-50 dark:bg-blue-500/10 p-2">
                    <div className="text-[10px] uppercase text-blue-600">Simulated</div>
                    <pre className="whitespace-pre-wrap text-[11px]">{JSON.stringify(s.scenario_metrics_json, null, 1)}</pre>
                  </div>
                </div>
                <p className="text-slate-500">{s.uncertainty_note}</p>
              </GlassCard>
            ))}
          </div>
        </div>
      )}

      {/* MODEL GOVERNANCE */}
      {activeTab === "governance" && (
        <GlassCard className="p-5 space-y-4">
          {governanceQuery.isLoading ? (
            <CardSkeleton />
          ) : governanceQuery.isError ? (
            <ErrorState message="Failed to load model governance." onRetry={() => governanceQuery.refetch()} />
          ) : (
            <div className="space-y-4 text-xs">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="rounded-xl bg-slate-50 dark:bg-slate-800/50 p-3">
                  <div className="text-slate-500 uppercase">M5 Governance Decisions</div>
                  <div className="text-lg font-bold">{governanceQuery.data?.governance_decisions?.length ?? 0}</div>
                </div>
                <div className="rounded-xl bg-slate-50 dark:bg-slate-800/50 p-3">
                  <div className="text-slate-500 uppercase">Active Drift Events</div>
                  <div className="text-lg font-bold">{governanceQuery.data?.active_drift_events?.length ?? 0}</div>
                </div>
                <div className="rounded-xl bg-slate-50 dark:bg-slate-800/50 p-3">
                  <div className="text-slate-500 uppercase">Tracked Outcomes</div>
                  <div className="text-lg font-bold">{governanceQuery.data?.outcome_tracking?.total ?? 0}</div>
                </div>
              </div>
              <div className="space-y-1.5">
                <h4 className="font-semibold text-sm">Registered Models & Engines</h4>
                {(overviewQuery.data?.models || []).map((m) => (
                  <div key={m.id} className="rounded-lg border border-slate-200 dark:border-slate-800 p-2.5 flex justify-between gap-2">
                    <span className="font-mono font-medium">{m.id}</span>
                    <span className="text-slate-500">{m.role}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </GlassCard>
      )}
    </div>
  );
}
