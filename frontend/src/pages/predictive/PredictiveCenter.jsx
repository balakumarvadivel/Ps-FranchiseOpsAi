import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { BarChart3, Boxes, Database, Gauge, Layers, Lightbulb, RefreshCw, ShieldAlert, Target, TrendingUp } from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, EmptyState, ErrorState } from "../../components/common/States";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { inventoryService } from "../../services/inventoryService";
import { outletService } from "../../services/outletService";
import { predictiveService } from "../../services/predictiveService";
import { compactCurrency, currency } from "../../utils/formatters";
import OutcomeIntelligenceTab from "./OutcomeIntelligenceTab";

const TABS = [
  { id: "forecasting", label: "Sales Forecasting", icon: TrendingUp },
  { id: "demand", label: "Inventory Demand", icon: Boxes },
  { id: "intelligence", label: "Forecast Intelligence", icon: Gauge },
  { id: "prescriptive", label: "Prescriptive Intelligence", icon: Lightbulb },
  { id: "outcomes", label: "Outcome Intelligence", icon: Target },
  { id: "coverage", label: "Data Coverage", icon: Database },
  { id: "datasets", label: "Datasets & Splits", icon: Layers },
  { id: "features", label: "Feature Catalog", icon: BarChart3 },
  { id: "quality", label: "Quality & Evaluations", icon: ShieldAlert },
];

const prioTone = { critical: "danger", high: "warning", medium: "info", low: "success", informational: "info" };

const govTone = {
  healthy: "success",
  under_review: "warning",
  degraded: "danger",
  insufficient_evidence: "info",
  unavailable: "danger",
};

const riskTone = { critical: "danger", high: "warning", medium: "info", low: "success", unknown: "info" };

const availTone = { available: "success", partial: "warning", unavailable: "info" };
const dqTone = { pass: "success", warning: "warning", fail: "danger" };
const fcTone = { completed: "success", baseline_fallback: "warning", insufficient_data: "info", failed: "danger" };

export default function PredictiveCenter() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const toast = useToast();
  const queryClient = useQueryClient();

  const [tab, setTab] = useState("forecasting");
  const [outletId, setOutletId] = useState(user?.outlet_id ? String(user.outlet_id) : "");
  const [frequency, setFrequency] = useState("daily");
  const [horizon, setHorizon] = useState(7);
  const [selectedForecastId, setSelectedForecastId] = useState(null);
  const [demandProductId, setDemandProductId] = useState("");
  const [demandHorizon, setDemandHorizon] = useState(14);
  const [selectedDemandId, setSelectedDemandId] = useState(null);
  const [scenType, setScenType] = useState("sales");
  const [scenName, setScenName] = useState("optimistic");
  const [scenAdj, setScenAdj] = useState(15);
  const [scenReplen, setScenReplen] = useState(0);
  const [activeScenario, setActiveScenario] = useState(null);

  const outletsQ = useQuery({
    queryKey: ["outlets", "predictive-selector"],
    queryFn: () => outletService.list({ limit: 100 }),
  });
  const outlets = Array.isArray(outletsQ.data) ? outletsQ.data : (outletsQ.data?.items || []);

  const forecastsQ = useQuery({
    queryKey: ["predictive", "forecasts", outletId],
    queryFn: () => predictiveService.forecasts(outletId ? { outlet_id: Number(outletId), limit: 20 } : { limit: 20 }),
    enabled: tab === "forecasting",
  });

  const activeId = selectedForecastId || forecastsQ.data?.items?.[0]?.id || null;
  const activeRun = (forecastsQ.data?.items || []).find((r) => r.id === activeId) || null;

  const pointsQ = useQuery({
    queryKey: ["predictive", "forecast-points", activeId],
    queryFn: () => predictiveService.forecastPoints(activeId),
    enabled: tab === "forecasting" && Boolean(activeId),
  });
  const compQ = useQuery({
    queryKey: ["predictive", "forecast-comparison", activeId],
    queryFn: () => predictiveService.forecastComparison(activeId),
    enabled: tab === "forecasting" && Boolean(activeId),
  });

  const productsQ = useQuery({
    queryKey: ["inventory", "products", "predictive-selector"],
    queryFn: () => inventoryService.listProducts(),
    enabled: tab === "demand",
  });
  const products = Array.isArray(productsQ.data) ? productsQ.data : (productsQ.data?.items || []);
  const activeDemandOutlet = outletId || (outlets[0]?.id ? String(outlets[0].id) : "");

  const demandListQ = useQuery({
    queryKey: ["predictive", "demand", activeDemandOutlet, demandProductId],
    queryFn: () =>
      predictiveService.demandForecasts({
        ...(activeDemandOutlet ? { outlet_id: Number(activeDemandOutlet) } : {}),
        ...(demandProductId ? { product_id: Number(demandProductId) } : {}),
        limit: 20,
      }),
    enabled: tab === "demand",
  });
  const activeDemandId = selectedDemandId || demandListQ.data?.items?.[0]?.id || null;
  const demandDetailQ = useQuery({
    queryKey: ["predictive", "demand-detail", activeDemandId],
    queryFn: () => predictiveService.demandDetail(activeDemandId),
    enabled: tab === "demand" && Boolean(activeDemandId),
  });

  const intelFilterParams = outletId ? { outlet_id: Number(outletId) } : {};
  const perfQ = useQuery({
    queryKey: ["predictive", "performance", outletId],
    queryFn: () => predictiveService.forecastPerformance(intelFilterParams),
    enabled: tab === "intelligence",
  });
  const cmpQ = useQuery({
    queryKey: ["predictive", "performance-compare", outletId],
    queryFn: () => predictiveService.forecastPerformanceCompare(intelFilterParams),
    enabled: tab === "intelligence",
  });
  const govQ = useQuery({
    queryKey: ["predictive", "governance", outletId],
    queryFn: () => predictiveService.forecastGovernance(intelFilterParams),
    enabled: tab === "intelligence",
  });
  const driftQ = useQuery({
    queryKey: ["predictive", "drift", outletId],
    queryFn: () => predictiveService.forecastDrift(intelFilterParams),
    enabled: tab === "intelligence",
  });

  const presSummaryQ = useQuery({
    queryKey: ["predictive", "prescriptive-summary", outletId],
    queryFn: () => predictiveService.prescriptiveSummary(intelFilterParams),
    enabled: tab === "prescriptive",
  });
  const presRecsQ = useQuery({
    queryKey: ["predictive", "prescriptive-recs", outletId],
    queryFn: () => predictiveService.prescriptiveRecs(intelFilterParams),
    enabled: tab === "prescriptive",
  });
  const presSalesRunsQ = useQuery({
    queryKey: ["predictive", "forecasts", "for-scenario", outletId],
    queryFn: () => predictiveService.forecasts(outletId ? { outlet_id: Number(outletId), limit: 10 } : { limit: 10 }),
    enabled: tab === "prescriptive",
  });
  const presDemandRunsQ = useQuery({
    queryKey: ["predictive", "demand", "for-scenario", outletId],
    queryFn: () => predictiveService.demandForecasts(outletId ? { outlet_id: Number(outletId), limit: 10 } : { limit: 10 }),
    enabled: tab === "prescriptive",
  });

  const genRecsMut = useMutation({
    mutationFn: () => predictiveService.generatePrescriptiveRecs(outletId ? { outlet_id: Number(outletId) } : {}),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["predictive"] });
      toast.success(`Generated ${res.generated_count} recommendation(s) (${res.skipped_duplicates} duplicate(s) skipped).`);
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Failed to generate recommendations."),
  });

  const transRecMut = useMutation({
    mutationFn: ({ id, target_status, reason }) =>
      predictiveService.transitionPrescriptiveRec(id, { target_status, reason }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["predictive"] });
      toast.success("Recommendation updated.");
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Unable to update recommendation."),
  });

  const eligibleBaselineId = useMemo(() => {
    const src = scenType === "sales" ? (presSalesRunsQ.data?.items || []) : (presDemandRunsQ.data?.items || []);
    return src.find((r) => r.status === "completed" || r.status === "baseline_fallback")?.id || null;
  }, [scenType, presSalesRunsQ.data, presDemandRunsQ.data]);

  const scenMut = useMutation({
    mutationFn: () =>
      predictiveService.runScenario({
        scenario_type: scenType,
        scenario_name: scenName,
        baseline_ref_id: eligibleBaselineId,
        adjustment_pct: scenName === "custom" ? Number(scenAdj) : undefined,
        hypothetical_replenishment_qty: scenType === "inventory" ? Number(scenReplen) : undefined,
      }),
    onSuccess: (res) => {
      setActiveScenario(res);
      toast.success("Scenario simulation computed (production records unchanged).");
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Scenario simulation failed."),
  });

  const runEvalMut = useMutation({
    mutationFn: () => predictiveService.runForecastEvaluations(outletId ? { outlet_id: Number(outletId) } : {}),
    onSuccess: (res) => {
      queryClient.invalidateQueries({ queryKey: ["predictive"] });
      toast.success(
        `Evaluated ${res.evaluated_count} completed, ${res.pending_count} pending, ${res.governance_decisions_count} governance decision(s).`
      );
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Evaluation refresh failed."),
  });

  const genDemandMut = useMutation({
    mutationFn: () =>
      predictiveService.generateDemandForecast({
        outlet_id: Number(activeDemandOutlet),
        product_id: Number(demandProductId),
        frequency: "daily",
        horizon: Number(demandHorizon),
      }),
    onSuccess: (res) => {
      setSelectedDemandId(res.demand_forecast.id);
      queryClient.invalidateQueries({ queryKey: ["predictive", "demand"] });
      toast.success(
        res.demand_forecast.status === "insufficient_data"
          ? "Insufficient demand history recorded (no forecast fabricated)."
          : `Demand forecast generated (${res.risk_assessment.stockout_risk_category} risk).`
      );
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Demand forecast failed."),
  });

  const demandChartData = useMemo(() => {
    const d = demandDetailQ.data;
    if (!d) return [];
    const hist = (d.demand_forecast?.historical_tail || []).map((h) => ({
      date: h.period_date,
      actual: Number(h.actual_demand),
      predicted: null,
    }));
    const fut = (d.points || []).map((p) => ({
      date: p.target_period_date,
      actual: null,
      predicted: Number(p.predicted_demand),
    }));
    return [...hist, ...fut];
  }, [demandDetailQ.data]);

  const coverageQ = useQuery({
    queryKey: ["predictive", "coverage"],
    queryFn: () => predictiveService.coverage(),
    enabled: tab === "coverage",
  });
  const datasetsQ = useQuery({
    queryKey: ["predictive", "datasets"],
    queryFn: () => predictiveService.datasets(),
    enabled: tab === "datasets",
  });
  const featuresQ = useQuery({
    queryKey: ["predictive", "features"],
    queryFn: () => predictiveService.features(),
    enabled: tab === "features",
  });
  const dqQ = useQuery({
    queryKey: ["predictive", "quality"],
    queryFn: () => predictiveService.qualityReports(),
    enabled: tab === "quality",
  });
  const evalQ = useQuery({
    queryKey: ["predictive", "evaluation"],
    queryFn: () => predictiveService.evaluations(),
    enabled: tab === "quality",
  });

  const generateMut = useMutation({
    mutationFn: () =>
      predictiveService.generateForecast({
        outlet_id: outletId ? Number(outletId) : null,
        frequency,
        horizon: Number(horizon),
      }),
    onSuccess: (res) => {
      setSelectedForecastId(res.forecast.id);
      queryClient.invalidateQueries({ queryKey: ["predictive", "forecasts"] });
      toast.success(
        res.forecast.status === "insufficient_data"
          ? "Forecast recorded as insufficient_data (no fabricated values)."
          : `Forecast generated using ${res.forecast.selected_model}.`
      );
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Forecast generation failed."),
  });

  const chartData = useMemo(() => {
    if (!pointsQ.data) return [];
    const hist = (pointsQ.data.historical_tail || []).map((h) => ({
      date: h.period_date,
      actual: Number(h.actual_sales),
      predicted: null,
      band: null,
    }));
    const fut = (pointsQ.data.points || []).map((p) => ({
      date: p.target_period_date,
      actual: null,
      predicted: Number(p.predicted_sales),
      band: p.lower_bound != null && p.upper_bound != null ? [Number(p.lower_bound), Number(p.upper_bound)] : null,
    }));
    return [...hist, ...fut];
  }, [pointsQ.data]);

  const cov = coverageQ.data;
  const horizonOptions = frequency === "daily" ? [7, 14, 30] : [4, 8, 12];

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="MODULE 5 · PREDICTIVE INTELLIGENCE (PHASES 5.1–5.2)"
        title="Predictive Intelligence & Sales Forecasting"
        subtitle="Real historical data coverage, chronological datasets, explainable sales forecasting with backtesting, and transparent evaluation metrics."
        actions={
          <button
            onClick={() => queryClient.invalidateQueries({ queryKey: ["predictive"] })}
            aria-label="Refresh predictive center"
            className="p-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
          >
            <RefreshCw size={15} />
          </button>
        }
      />

      <GlassCard className="p-5">
        <div className="flex flex-wrap gap-2 border-b border-slate-200 dark:border-slate-800 pb-3 mb-5">
          {TABS.map((t) => (
            <button
              key={t.id}
              onClick={() => setTab(t.id)}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium border transition-all ${
                tab === t.id
                  ? "border-blue-300 bg-blue-50 text-blue-700 dark:bg-blue-500/10 dark:border-blue-500/30 dark:text-blue-300"
                  : "border-slate-200 dark:border-slate-700 text-slate-500 dark:text-slate-400"
              }`}
            >
              <t.icon size={13} /> {t.label}
            </button>
          ))}
        </div>

        {tab === "forecasting" && (
          <div className="space-y-5">
            <div className="flex flex-wrap items-end gap-3">
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Outlet Scope</label>
                <select
                  value={outletId}
                  onChange={(e) => {
                    setOutletId(e.target.value);
                    setSelectedForecastId(null);
                  }}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 min-w-[180px]"
                >
                  {isAdmin && <option value="">Network (all authorized)</option>}
                  {outlets.map((o) => (
                    <option key={o.id} value={String(o.id)}>{o.name}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Frequency</label>
                <select
                  value={frequency}
                  onChange={(e) => {
                    const next = e.target.value;
                    setFrequency(next);
                    setHorizon(next === "daily" ? 7 : 4);
                  }}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                >
                  <option value="daily">Daily</option>
                  <option value="weekly">Weekly</option>
                </select>
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Horizon</label>
                <select
                  value={horizon}
                  onChange={(e) => setHorizon(Number(e.target.value))}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                >
                  {horizonOptions.map((h) => (
                    <option key={h} value={h}>{h} {frequency === "daily" ? "days" : "weeks"}</option>
                  ))}
                </select>
              </div>
              <button
                onClick={() => generateMut.mutate()}
                disabled={generateMut.isPending || (!isAdmin && !outletId)}
                className="px-4 py-2 rounded-lg text-xs font-medium text-white bg-gradient-to-r from-blue-600 to-purple-600 hover:opacity-95 disabled:opacity-50"
              >
                {generateMut.isPending ? "Generating..." : "Generate Forecast"}
              </button>
            </div>

            {forecastsQ.isLoading ? <CardSkeleton /> : forecastsQ.isError ? (
              <ErrorState message="Couldn't load sales forecasts." onRetry={forecastsQ.refetch} />
            ) : !activeRun ? (
              <EmptyState
                title="No sales forecasts generated yet"
                subtitle="Choose an outlet scope, frequency, and horizon above, then click Generate Forecast."
              />
            ) : (
              <div className="space-y-5">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <StatusBadge label={`Status: ${activeRun.status}`} tone={fcTone[activeRun.status] || "info"} />
                  {activeRun.selected_model && (
                    <StatusBadge
                      label={`Model: ${activeRun.selected_model} (${activeRun.selected_model_version})`}
                      tone={activeRun.is_baseline_fallback ? "warning" : "success"}
                    />
                  )}
                  <span className="text-slate-400">
                    {activeRun.training_start && activeRun.training_end
                      ? `Train: ${activeRun.training_start} → ${activeRun.training_end} (${activeRun.training_periods} periods)`
                      : `Observed: ${activeRun.observed_active_periods} active period(s)`}
                  </span>
                  {activeRun.created_at && (
                    <span className="text-slate-400">· Generated {new Date(activeRun.created_at).toLocaleString()}</span>
                  )}
                </div>

                {activeRun.status === "insufficient_data" ? (
                  <div className="rounded-xl border border-amber-200 dark:border-amber-500/30 bg-amber-50/70 dark:bg-amber-500/5 p-4 text-xs text-amber-800 dark:text-amber-200">
                    <p className="font-semibold mb-1">Insufficient Historical Data — No Forecast Fabricated</p>
                    <p>{activeRun.status_reason}</p>
                  </div>
                ) : (
                  <>
                    <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
                      {[
                        { label: "MAE", value: activeRun.mae != null ? currency(activeRun.mae) : "—" },
                        { label: "RMSE", value: activeRun.rmse != null ? currency(activeRun.rmse) : "—" },
                        { label: "MAPE (zero-safe)", value: activeRun.mape_pct != null ? `${activeRun.mape_pct}%` : "n/a" },
                        { label: "sMAPE", value: activeRun.smape_pct != null ? `${activeRun.smape_pct}%` : "n/a" },
                        { label: "Forecast Bias", value: activeRun.forecast_bias != null ? currency(activeRun.forecast_bias) : "—" },
                      ].map((m) => (
                        <div key={m.label} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                          <p className="text-[11px] text-slate-400">{m.label}</p>
                          <p className="text-base font-semibold text-slate-900 dark:text-white tabular-nums">{m.value}</p>
                        </div>
                      ))}
                    </div>

                    <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2 mb-3 text-xs">
                        <p className="font-semibold text-slate-800 dark:text-slate-100">
                          Actual Historical Sales vs. Predicted Sales ({activeRun.frequency})
                        </p>
                        <span className="text-[11px] text-slate-400">
                          {activeRun.interval_coverage_pct != null
                            ? `Shaded band: nominal ${activeRun.interval_coverage_pct}% prediction interval (not a confidence interval)`
                            : "Prediction interval omitted (insufficient residuals)"}
                        </span>
                      </div>
                      <div className="h-64 w-full">
                        <ResponsiveContainer width="100%" height="100%">
                          <ComposedChart data={chartData}>
                            <CartesianGrid strokeDasharray="3 3" strokeOpacity={0.2} />
                            <XAxis dataKey="date" tick={{ fontSize: 10 }} />
                            <YAxis tickFormatter={compactCurrency} tick={{ fontSize: 10 }} width={68} />
                            <Tooltip
                              formatter={(val, name) => {
                                if (Array.isArray(val)) return [`${currency(val[0])} – ${currency(val[1])}`, "Prediction Interval"];
                                return [currency(val), name === "actual" ? "Actual Sales" : "Predicted Sales"];
                              }}
                            />
                            <Area type="monotone" dataKey="band" fill="#818cf8" fillOpacity={0.18} stroke="none" name="band" />
                            <Line type="monotone" dataKey="actual" stroke="#2563eb" strokeWidth={2} dot={false} connectNulls name="actual" />
                            <Line type="monotone" dataKey="predicted" stroke="#9333ea" strokeWidth={2} strokeDasharray="5 4" dot={{ r: 2 }} connectNulls name="predicted" />
                          </ComposedChart>
                        </ResponsiveContainer>
                      </div>
                      {activeRun.interval_assumptions && (
                        <p className="text-[11px] text-slate-400 mt-2">{activeRun.interval_assumptions}</p>
                      )}
                    </div>

                    {compQ.data?.models?.length > 0 && (
                      <div className="overflow-x-auto">
                        <p className="text-xs font-semibold text-slate-700 dark:text-slate-200 mb-2">
                          Chronological Backtest Model Comparison
                        </p>
                        <p className="text-[11px] text-slate-400 mb-2">{compQ.data.selection_reason}</p>
                        <table className="w-full text-xs min-w-[680px]">
                          <thead>
                            <tr className="text-left text-[11px] uppercase text-slate-400 border-b border-slate-200 dark:border-slate-800">
                              <th className="py-2 pr-3">Model</th>
                              <th className="py-2 pr-3">Family</th>
                              <th className="py-2 pr-3">Status</th>
                              <th className="py-2 pr-3">Folds / n</th>
                              <th className="py-2 pr-3">MAE</th>
                              <th className="py-2 pr-3">RMSE</th>
                              <th className="py-2 pr-3">MAPE</th>
                            </tr>
                          </thead>
                          <tbody>
                            {compQ.data.models.map((m) => (
                              <tr key={m.model_name} className="border-b border-slate-100 dark:border-slate-800/60">
                                <td className="py-2 pr-3 font-medium text-slate-800 dark:text-slate-100">
                                  {m.model_name} {m.is_selected && <StatusBadge label="Selected" tone="success" />}
                                </td>
                                <td className="py-2 pr-3 text-slate-500">{m.model_family}</td>
                                <td className="py-2 pr-3 text-slate-500">{m.skip_reason || m.status}</td>
                                <td className="py-2 pr-3 tabular-nums">{m.backtest_folds} / {m.backtest_samples}</td>
                                <td className="py-2 pr-3 tabular-nums">{m.mae != null ? currency(m.mae) : "—"}</td>
                                <td className="py-2 pr-3 tabular-nums">{m.rmse != null ? currency(m.rmse) : "—"}</td>
                                <td className="py-2 pr-3 tabular-nums">{m.mape_pct != null ? `${m.mape_pct}%` : "n/a"}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </>
                )}

                <div>
                  <p className="text-xs font-semibold text-slate-700 dark:text-slate-200 mb-2">Forecast History</p>
                  <div className="space-y-1.5 text-xs">
                    {(forecastsQ.data?.items || []).slice(0, 8).map((r) => (
                      <button
                        key={r.id}
                        onClick={() => setSelectedForecastId(r.id)}
                        className={`w-full text-left rounded-lg border px-3 py-2 flex items-center justify-between gap-2 ${
                          r.id === activeId
                            ? "border-blue-400 bg-blue-50/50 dark:bg-blue-500/10"
                            : "border-slate-200 dark:border-slate-800"
                        }`}
                      >
                        <span>
                          #{r.id} · {r.frequency} · {r.horizon} steps · {r.selected_model || "no model"}
                        </span>
                        <StatusBadge label={r.status} tone={fcTone[r.status] || "info"} />
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {tab === "demand" && (
          <div className="space-y-5">
            <div className="flex flex-wrap items-end gap-3">
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Outlet</label>
                <select
                  aria-label="Demand Outlet"
                  value={activeDemandOutlet}
                  onChange={(e) => {
                    setOutletId(e.target.value);
                    setSelectedDemandId(null);
                  }}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 min-w-[180px]"
                >
                  {outlets.map((o) => (
                    <option key={o.id} value={String(o.id)}>{o.name}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Product</label>
                <select
                  aria-label="Demand Product"
                  value={demandProductId}
                  onChange={(e) => {
                    setDemandProductId(e.target.value);
                    setSelectedDemandId(null);
                  }}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 min-w-[200px]"
                >
                  <option value="">Select a product...</option>
                  {products.map((p) => (
                    <option key={p.id} value={String(p.id)}>{p.name} ({p.sku})</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Horizon</label>
                <select
                  aria-label="Demand Horizon"
                  value={demandHorizon}
                  onChange={(e) => setDemandHorizon(Number(e.target.value))}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                >
                  <option value={7}>7 days</option>
                  <option value={14}>14 days</option>
                  <option value={30}>30 days</option>
                </select>
              </div>
              <button
                onClick={() => genDemandMut.mutate()}
                disabled={genDemandMut.isPending || !activeDemandOutlet || !demandProductId}
                className="px-4 py-2 rounded-lg text-xs font-medium text-white bg-gradient-to-r from-blue-600 to-purple-600 hover:opacity-95 disabled:opacity-50"
              >
                {genDemandMut.isPending ? "Forecasting..." : "Generate Demand Forecast"}
              </button>
            </div>

            {demandListQ.isLoading ? <CardSkeleton /> : demandListQ.isError ? (
              <ErrorState message="Couldn't load inventory demand forecasts." onRetry={demandListQ.refetch} />
            ) : !demandDetailQ.data ? (
              <EmptyState
                title="No inventory demand forecasts yet"
                subtitle="Select an outlet and product above, then click Generate Demand Forecast. All replenishment quantities remain advisory-only."
              />
            ) : (
              <div className="space-y-4">
                {(() => {
                  const df = demandDetailQ.data.demand_forecast;
                  const rk = demandDetailQ.data.risk_assessment;
                  return (
                    <>
                      <div className="flex flex-wrap items-center gap-2 text-xs">
                        <StatusBadge label={`Status: ${df.status}`} tone={fcTone[df.status] || "info"} />
                        {df.selected_model && (
                          <StatusBadge label={`Model: ${df.selected_model}`} tone={df.is_baseline_fallback ? "warning" : "success"} />
                        )}
                        {rk && (
                          <StatusBadge label={`Stockout Risk: ${rk.stockout_risk_category}`} tone={riskTone[rk.stockout_risk_category] || "info"} />
                        )}
                        {df.is_intermittent && <StatusBadge label="Intermittent demand" tone="warning" />}
                      </div>

                      {rk && (
                        <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
                          {[
                            { label: "Current Stock (Snapshot)", value: rk.current_stock },
                            { label: "Forecast Demand (Units)", value: rk.forecast_horizon_demand != null ? rk.forecast_horizon_demand.toFixed(1) : "n/a" },
                            { label: "Est. Days of Cover", value: rk.estimated_days_of_cover != null ? `${rk.estimated_days_of_cover} d` : "n/a" },
                            { label: "Reorder Level", value: rk.reorder_level },
                            { label: "Suggested Replenish (Advisory)", value: rk.suggested_replenishment_qty != null ? `${rk.suggested_replenishment_qty} units` : "Withheld" },
                          ].map((k) => (
                            <div key={k.label} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                              <p className="text-[11px] text-slate-400">{k.label}</p>
                              <p className="text-base font-semibold text-slate-900 dark:text-white tabular-nums">{k.value}</p>
                            </div>
                          ))}
                        </div>
                      )}

                      {df.status === "insufficient_data" ? (
                        <div className="rounded-xl border border-amber-200 dark:border-amber-500/30 bg-amber-50/70 dark:bg-amber-500/5 p-4 text-xs text-amber-800 dark:text-amber-200">
                          <p className="font-semibold mb-1">Insufficient Product Demand History — No Forecast Fabricated</p>
                          <p>{df.status_reason}</p>
                        </div>
                      ) : (
                        <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4">
                          <p className="text-xs font-semibold text-slate-800 dark:text-slate-100 mb-3">
                            Actual Historical Units Sold vs. Predicted Demand (Units)
                          </p>
                          <div className="h-56 w-full">
                            <ResponsiveContainer width="100%" height="100%">
                              <ComposedChart data={demandChartData}>
                                <CartesianGrid strokeDasharray="3 3" strokeOpacity={0.2} />
                                <XAxis dataKey="date" tick={{ fontSize: 10 }} />
                                <YAxis tick={{ fontSize: 10 }} width={48} />
                                <Tooltip />
                                <Line type="monotone" dataKey="actual" stroke="#2563eb" strokeWidth={2} dot={false} connectNulls name="Actual Demand (units)" />
                                <Line type="monotone" dataKey="predicted" stroke="#9333ea" strokeWidth={2} strokeDasharray="5 4" dot={{ r: 2 }} connectNulls name="Predicted Demand (units)" />
                              </ComposedChart>
                            </ResponsiveContainer>
                          </div>
                          {df.mae != null && (
                            <p className="text-[11px] text-slate-400 mt-2 tabular-nums">
                              Backtest: MAE {df.mae} units · RMSE {df.rmse} units · MAPE {df.mape_pct != null ? `${df.mape_pct}%` : "n/a"} · Bias {df.forecast_bias}
                            </p>
                          )}
                        </div>
                      )}

                      <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3.5 text-xs space-y-1 text-slate-600 dark:text-slate-300">
                        {rk && <p><strong>Advisory Basis:</strong> {rk.replenishment_basis}</p>}
                        {df.possible_censored_demand && (
                          <p className="text-amber-700 dark:text-amber-300"><strong>Censored Demand Notice:</strong> {df.censored_demand_note}</p>
                        )}
                      </div>
                    </>
                  );
                })()}
              </div>
            )}
          </div>
        )}

        {tab === "intelligence" && (
          <div className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-2">
                <select
                  aria-label="Intelligence Outlet"
                  value={outletId}
                  onChange={(e) => setOutletId(e.target.value)}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 min-w-[180px]"
                >
                  {isAdmin && <option value="">All authorized outlets</option>}
                  {outlets.map((o) => (
                    <option key={o.id} value={String(o.id)}>{o.name}</option>
                  ))}
                </select>
              </div>
              <button
                onClick={() => runEvalMut.mutate()}
                disabled={runEvalMut.isPending || (!isAdmin && !outletId)}
                className="px-4 py-2 rounded-lg text-xs font-medium text-white bg-gradient-to-r from-blue-600 to-purple-600 hover:opacity-95 disabled:opacity-50"
              >
                {runEvalMut.isPending ? "Evaluating..." : "Run Actualization & Governance"}
              </button>
            </div>

            {perfQ.isLoading ? <CardSkeleton /> : perfQ.isError ? (
              <ErrorState message="Couldn't load forecast intelligence." onRetry={perfQ.refetch} />
            ) : perfQ.data && (
              <div className="space-y-5">
                <div className="grid grid-cols-2 sm:grid-cols-6 gap-3">
                  {[
                    { label: "Total Evaluated Runs", value: perfQ.data.total_forecast_runs },
                    { label: "Evaluated", value: perfQ.data.evaluated_forecasts },
                    { label: "Pending Actuals", value: perfQ.data.pending_actuals },
                    { label: "Overall WAPE", value: perfQ.data.overall_metrics?.wape_pct != null ? `${perfQ.data.overall_metrics.wape_pct}%` : "n/a" },
                    { label: "Under Review", value: perfQ.data.governance_counts?.under_review ?? 0 },
                    { label: "Degraded", value: perfQ.data.governance_counts?.degraded ?? 0 },
                  ].map((k) => (
                    <div key={k.label} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                      <p className="text-[11px] text-slate-400">{k.label}</p>
                      <p className="text-base font-semibold text-slate-900 dark:text-white tabular-nums">{k.value}</p>
                    </div>
                  ))}
                </div>

                {perfQ.data.evaluated_observations === 0 ? (
                  <EmptyState
                    title="No actualized forecast observations yet"
                    subtitle="Forecast accuracy is only computed after forecast periods complete and actual outcomes exist. Click Run Actualization & Governance after periods close."
                  />
                ) : (
                  <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4">
                    <p className="text-xs font-semibold text-slate-800 dark:text-slate-100 mb-3">
                      Actual vs. Predicted Forecast Accuracy Trend
                    </p>
                    <div className="h-52 w-full">
                      <ResponsiveContainer width="100%" height="100%">
                        <ComposedChart data={perfQ.data.trend_points || []}>
                          <CartesianGrid strokeDasharray="3 3" strokeOpacity={0.2} />
                          <XAxis dataKey="target_period_date" tick={{ fontSize: 10 }} />
                          <YAxis tick={{ fontSize: 10 }} width={56} />
                          <Tooltip />
                          <Line type="monotone" dataKey="actual_value" stroke="#2563eb" strokeWidth={2} dot={false} name="Actual" />
                          <Line type="monotone" dataKey="predicted_value" stroke="#9333ea" strokeWidth={2} strokeDasharray="5 4" dot={{ r: 2 }} name="Predicted" />
                        </ComposedChart>
                      </ResponsiveContainer>
                    </div>
                  </div>
                )}

                <div className="overflow-x-auto">
                  <p className="text-xs font-semibold text-slate-700 dark:text-slate-200 mb-2">
                    Real-World Model Comparison (Advisory Governance)
                  </p>
                  {cmpQ.data?.sample_size_mismatch_warning && (
                    <p className="text-[11px] text-amber-600 dark:text-amber-300 mb-2">
                      Note: Models below were evaluated on different observation counts; interpret rankings carefully.
                    </p>
                  )}
                  {(cmpQ.data?.models || []).length === 0 ? (
                    <p className="text-xs text-slate-400">No actualized model comparisons available yet.</p>
                  ) : (
                    <table className="w-full text-xs min-w-[680px]">
                      <thead>
                        <tr className="text-left text-[11px] uppercase text-slate-400 border-b border-slate-200 dark:border-slate-800">
                          <th className="py-2 pr-3">Model</th>
                          <th className="py-2 pr-3">Type</th>
                          <th className="py-2 pr-3">n</th>
                          <th className="py-2 pr-3">MAE</th>
                          <th className="py-2 pr-3">RMSE</th>
                          <th className="py-2 pr-3">WAPE</th>
                          <th className="py-2 pr-3">Bias</th>
                          <th className="py-2 pr-3">Governance</th>
                        </tr>
                      </thead>
                      <tbody>
                        {cmpQ.data.models.map((m) => (
                          <tr key={`${m.forecast_type}:${m.model_name}`} className="border-b border-slate-100 dark:border-slate-800/60">
                            <td className="py-2 pr-3 font-medium text-slate-800 dark:text-slate-100">{m.model_name}</td>
                            <td className="py-2 pr-3 text-slate-500">{m.forecast_type}</td>
                            <td className="py-2 pr-3 tabular-nums">{m.evaluation_count}</td>
                            <td className="py-2 pr-3 tabular-nums">{m.mae}</td>
                            <td className="py-2 pr-3 tabular-nums">{m.rmse}</td>
                            <td className="py-2 pr-3 tabular-nums">{m.wape_pct != null ? `${m.wape_pct}%` : "n/a"}</td>
                            <td className="py-2 pr-3 tabular-nums">{m.forecast_bias}</td>
                            <td className="py-2 pr-3"><StatusBadge label={m.governance_status} tone={govTone[m.governance_status] || "info"} /></td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>

                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  <div className="space-y-2">
                    <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Governance Decisions</p>
                    {(govQ.data?.items || []).length === 0 ? (
                      <p className="text-xs text-slate-400">No governance decisions recorded yet.</p>
                    ) : (
                      govQ.data.items.slice(0, 6).map((g) => (
                        <div key={g.decision_uid} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 text-xs space-y-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium text-slate-800 dark:text-slate-100">{g.model_name} ({g.forecast_type})</span>
                            <StatusBadge label={g.status_after} tone={govTone[g.status_after] || "info"} />
                          </div>
                          <p className="text-slate-500 dark:text-slate-400">{g.reason}</p>
                        </div>
                      ))
                    )}
                  </div>
                  <div className="space-y-2">
                    <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Operational Drift Monitoring</p>
                    {(driftQ.data?.items || []).length === 0 ? (
                      <p className="text-xs text-slate-400">No operational drift events detected.</p>
                    ) : (
                      driftQ.data.items.slice(0, 6).map((d) => (
                        <div key={d.drift_uid} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 text-xs space-y-1">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium text-slate-800 dark:text-slate-100">{d.drift_type} · {d.model_name}</span>
                            <StatusBadge label={d.status} tone={d.status === "active" ? "danger" : "success"} />
                          </div>
                          <p className="text-slate-500 dark:text-slate-400">{d.explanation}</p>
                        </div>
                      ))
                    )}
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {tab === "prescriptive" && (
          <div className="space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Advisory decision-support only — never modifies inventory, prices, staff, or purchase orders automatically.
              </p>
              <button
                onClick={() => genRecsMut.mutate()}
                disabled={genRecsMut.isPending || (!isAdmin && !outletId)}
                className="px-4 py-2 rounded-lg text-xs font-medium text-white bg-gradient-to-r from-blue-600 to-purple-600 hover:opacity-95 disabled:opacity-50"
              >
                {genRecsMut.isPending ? "Analyzing..." : "Generate Recommendations"}
              </button>
            </div>

            {presSummaryQ.data && (
              <div className="grid grid-cols-2 sm:grid-cols-6 gap-3">
                {[
                  { label: "Total", value: presSummaryQ.data.total },
                  { label: "Critical / High", value: presSummaryQ.data.critical_or_high },
                  { label: "Awaiting Review", value: presSummaryQ.data.awaiting_review },
                  { label: "Completed", value: presSummaryQ.data.completed },
                  { label: "Insufficient Evidence", value: presSummaryQ.data.insufficient_evidence },
                  { label: "Drift Flagged", value: presSummaryQ.data.drift_flagged },
                ].map((k) => (
                  <div key={k.label} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                    <p className="text-[11px] text-slate-400">{k.label}</p>
                    <p className="text-base font-semibold text-slate-900 dark:text-white tabular-nums">{k.value}</p>
                  </div>
                ))}
              </div>
            )}

            <div className="space-y-2.5">
              <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Evidence-Backed Recommendations</p>
              {presRecsQ.isLoading ? <CardSkeleton /> : presRecsQ.isError ? (
                <ErrorState message="Couldn't load prescriptive recommendations." onRetry={presRecsQ.refetch} />
              ) : (presRecsQ.data?.items || []).length === 0 ? (
                <EmptyState
                  title="No prescriptive recommendations yet"
                  subtitle="Click Generate Recommendations after running sales/demand forecasts and actualizations."
                />
              ) : (
                presRecsQ.data.items.map((rec) => (
                  <div key={rec.recommendation_uid} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3.5 space-y-2 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusBadge label={rec.priority} tone={prioTone[rec.priority] || "info"} />
                        <StatusBadge label={rec.status} tone={rec.status === "accepted" || rec.status === "completed" ? "success" : "warning"} />
                        <StatusBadge label={`gov: ${rec.governance_status}`} tone={govTone[rec.governance_status] || "info"} />
                        {rec.drift_detected && <StatusBadge label="Drift detected" tone="danger" />}
                        <span className="text-[11px] text-slate-400">{rec.category} · score {rec.priority_score}</span>
                      </div>
                      {["generated", "pending_review"].includes(rec.status) && (
                        <div className="flex items-center gap-2">
                          <button
                            onClick={() => transRecMut.mutate({ id: rec.id, target_status: "accepted" })}
                            className="px-2.5 py-1 rounded-lg bg-emerald-600 text-white"
                          >
                            Accept
                          </button>
                          <button
                            onClick={() => transRecMut.mutate({ id: rec.id, target_status: "rejected", reason: "Reviewed and declined in Predictive Center" })}
                            className="px-2.5 py-1 rounded-lg border border-rose-300 text-rose-600"
                          >
                            Reject
                          </button>
                        </div>
                      )}
                    </div>
                    <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{rec.title}</p>
                    <p className="text-slate-500 dark:text-slate-400">{rec.description}</p>
                    <p className="text-[11px] text-slate-400">
                      <strong>Priority basis:</strong> {rec.priority_explanation} · <strong>Uncertainty:</strong> {rec.uncertainty_note}
                    </p>
                  </div>
                ))
              )}
            </div>

            <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 space-y-4">
              <div className="flex flex-wrap items-end gap-3">
                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">Scenario Type</label>
                  <select
                    aria-label="Scenario Type"
                    value={scenType}
                    onChange={(e) => { setScenType(e.target.value); setActiveScenario(null); }}
                    className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                  >
                    <option value="sales">Sales Scenario</option>
                    <option value="inventory">Inventory Scenario</option>
                  </select>
                </div>
                <div>
                  <label className="block text-[11px] text-slate-400 mb-1">Preset</label>
                  <select
                    aria-label="Scenario Preset"
                    value={scenName}
                    onChange={(e) => setScenName(e.target.value)}
                    className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                  >
                    <option value="baseline">Baseline (0%)</option>
                    <option value="optimistic">Optimistic (+15%)</option>
                    <option value="conservative">Conservative (-15%)</option>
                    <option value="custom">Custom %</option>
                  </select>
                </div>
                {scenName === "custom" && (
                  <div>
                    <label className="block text-[11px] text-slate-400 mb-1">Adjustment %</label>
                    <input
                      type="number"
                      min={-90}
                      max={200}
                      value={scenAdj}
                      onChange={(e) => setScenAdj(Number(e.target.value))}
                      className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 w-24"
                    />
                  </div>
                )}
                {scenType === "inventory" && (
                  <div>
                    <label className="block text-[11px] text-slate-400 mb-1">Hypothetical Replenish</label>
                    <input
                      type="number"
                      min={0}
                      value={scenReplen}
                      onChange={(e) => setScenReplen(Number(e.target.value))}
                      className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 w-28"
                    />
                  </div>
                )}
                <button
                  onClick={() => scenMut.mutate()}
                  disabled={scenMut.isPending || !eligibleBaselineId}
                  className="px-4 py-2 rounded-lg text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50"
                >
                  {scenMut.isPending ? "Simulating..." : "Run Scenario Simulation"}
                </button>
              </div>
              {!eligibleBaselineId && (
                <p className="text-[11px] text-slate-400">Generate a valid {scenType === "sales" ? "sales" : "inventory demand"} forecast first to use as the simulation baseline.</p>
              )}
              {activeScenario && (
                <div className="space-y-2">
                  <p className="text-xs text-slate-500 dark:text-slate-400">{activeScenario.uncertainty_note}</p>
                  <div className="h-52 w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <ComposedChart data={activeScenario.points_comparison || []}>
                        <CartesianGrid strokeDasharray="3 3" strokeOpacity={0.2} />
                        <XAxis dataKey="period_date" tick={{ fontSize: 10 }} />
                        <YAxis tick={{ fontSize: 10 }} width={56} />
                        <Tooltip />
                        <Line type="monotone" dataKey="baseline" stroke="#2563eb" strokeWidth={2} dot={false} name="Baseline" />
                        <Line type="monotone" dataKey="scenario" stroke="#9333ea" strokeWidth={2} strokeDasharray="5 4" dot={false} name="Scenario" />
                      </ComposedChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}

        {tab === "coverage" && (
          coverageQ.isLoading ? <CardSkeleton /> : coverageQ.isError ? (
            <ErrorState message="Couldn't load historical data coverage." onRetry={coverageQ.refetch} />
          ) : cov && (
            <div className="space-y-5">
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {[
                  { label: "Sales Records", value: cov.sales_history?.total_records ?? 0 },
                  { label: "Active Days", value: cov.sales_history?.observed_active_days ?? 0 },
                  { label: "Missing Calendar Days", value: cov.sales_history?.missing_calendar_days ?? 0 },
                  { label: "Coverage Ratio", value: `${((cov.sales_history?.coverage_ratio ?? 0) * 100).toFixed(1)}%` },
                  { label: "Earliest Sale", value: cov.sales_history?.earliest_date || "No data" },
                  { label: "Latest Sale", value: cov.sales_history?.latest_date || "No data" },
                  { label: "Daily Training Ready", value: cov.sales_history?.sufficient_for_daily_training ? "Yes" : "Insufficient" },
                  { label: "Inventory Snapshots", value: cov.inventory_snapshot?.total_snapshot_rows ?? 0 },
                ].map((k) => (
                  <div key={k.label} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                    <p className="text-[11px] text-slate-400">{k.label}</p>
                    <p className="text-base font-semibold text-slate-900 dark:text-white tabular-nums">{k.value}</p>
                  </div>
                ))}
              </div>
              <div className="rounded-xl border border-amber-200 dark:border-amber-500/30 bg-amber-50/70 dark:bg-amber-500/5 p-3.5 text-xs text-amber-800 dark:text-amber-200">
                <p className="font-semibold mb-1">Missing historical source domains (not fabricated)</p>
                <p>{(cov.missing_source_domains || []).join(" · ")}</p>
              </div>
            </div>
          )
        )}

        {tab === "outcomes" && <OutcomeIntelligenceTab outletId={outletId} />}

        {tab === "datasets" && (
          datasetsQ.isLoading ? <CardSkeleton /> : datasetsQ.isError ? (
            <ErrorState message="Couldn't load predictive datasets." onRetry={datasetsQ.refetch} />
          ) : (datasetsQ.data?.items || []).length === 0 ? (
            <EmptyState
              title="No predictive datasets prepared yet"
              subtitle="Use POST /api/v1/predictive/datasets to generate a reproducible chronological dataset version."
            />
          ) : (
            <div className="space-y-2.5 text-xs">
              {datasetsQ.data.items.map((d) => (
                <div key={d.id} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3.5 flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="font-semibold text-slate-800 dark:text-slate-100">{d.name}</p>
                    <p className="text-slate-400 font-mono text-[11px]">{d.dataset_key} · {d.scope_type} · {d.granularity}</p>
                  </div>
                  <StatusBadge label={`outlet: ${d.outlet_id ?? "network"}`} tone="info" />
                </div>
              ))}
            </div>
          )
        )}

        {tab === "features" && (
          featuresQ.isLoading ? <CardSkeleton /> : featuresQ.isError ? (
            <ErrorState message="Couldn't load feature catalog." onRetry={featuresQ.refetch} />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs min-w-[720px]">
                <thead>
                  <tr className="text-left text-[11px] uppercase text-slate-400 border-b border-slate-200 dark:border-slate-800">
                    <th className="py-2 pr-3">Feature</th>
                    <th className="py-2 pr-3">Group</th>
                    <th className="py-2 pr-3">Availability</th>
                    <th className="py-2 pr-3">Leakage Safe</th>
                    <th className="py-2 pr-3">Formula / Source Note</th>
                  </tr>
                </thead>
                <tbody>
                  {(featuresQ.data?.items || []).map((f) => (
                    <tr key={f.feature_key} className="border-b border-slate-100 dark:border-slate-800/60">
                      <td className="py-2.5 pr-3">
                        <p className="font-medium text-slate-800 dark:text-slate-100">{f.name}</p>
                        <p className="font-mono text-[11px] text-slate-400">{f.feature_key}</p>
                      </td>
                      <td className="py-2.5 pr-3 text-slate-500">{f.feature_group}</td>
                      <td className="py-2.5 pr-3"><StatusBadge label={f.availability_status} tone={availTone[f.availability_status] || "info"} /></td>
                      <td className="py-2.5 pr-3">{f.is_leakage_safe ? "Yes" : "Snapshot only"}</td>
                      <td className="py-2.5 pr-3 text-slate-500">{f.requires_future_source || f.formula_summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        )}

        {tab === "quality" && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="space-y-2">
              <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Data-Quality Reports</p>
              {dqQ.isLoading ? <CardSkeleton /> : dqQ.isError ? (
                <ErrorState message="Couldn't load quality reports." onRetry={dqQ.refetch} />
              ) : (dqQ.data?.items || []).length === 0 ? (
                <EmptyState title="No data-quality reports yet" />
              ) : (
                dqQ.data.items.map((r) => (
                  <div key={r.report_uid} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 text-xs flex items-center justify-between gap-2">
                    <div>
                      <p className="font-medium text-slate-800 dark:text-slate-100">{r.date_start} → {r.date_end}</p>
                      <p className="text-slate-400">Score: {r.quality_score}/100 · {r.total_records_checked} record(s) · {r.issues.length} issue(s)</p>
                    </div>
                    <StatusBadge label={r.overall_status} tone={dqTone[r.overall_status] || "info"} />
                  </div>
                ))
              )}
            </div>

            <div className="space-y-2">
              <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Model Evaluation History</p>
              {evalQ.isLoading ? <CardSkeleton /> : evalQ.isError ? (
                <ErrorState message="Couldn't load evaluation history." onRetry={evalQ.refetch} />
              ) : (evalQ.data?.items || []).length === 0 ? (
                <EmptyState
                  title="No standalone evaluations recorded yet"
                  subtitle="Forecast backtest evaluations are stored per forecast run in the Sales Forecasting tab."
                />
              ) : (
                evalQ.data.items.map((e) => (
                  <div key={e.evaluation_uid} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 text-xs space-y-1">
                    <p className="font-semibold text-slate-800 dark:text-slate-100">{e.model_identifier} ({e.model_version})</p>
                    <p className="text-slate-400 tabular-nums">
                      n={e.sample_count} · MAE {e.mae} · RMSE {e.rmse} · MAPE {e.mape_pct != null ? `${e.mape_pct}%` : "n/a"} · Bias {e.forecast_bias}
                    </p>
                  </div>
                ))
              )}
            </div>
          </div>
        )}
      </GlassCard>
    </div>
  );
}
