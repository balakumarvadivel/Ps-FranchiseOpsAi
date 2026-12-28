import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BarChart3,
  AlertTriangle,
  CheckCircle2,
  GitCompare,
  Network,
  Play,
  TrendingUp,
  BookOpen,
  Lightbulb,
} from "lucide-react";
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  LineChart,
  Line,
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
import { benchmarkingService } from "../../services/benchmarkingService";

const TABS = [
  { id: "overview", label: "Overview & Rankings", icon: BarChart3 },
  { id: "compare", label: "Compare Outlets", icon: GitCompare },
  { id: "trends", label: "Trends", icon: TrendingUp },
  { id: "findings", label: "Findings & Actions", icon: Lightbulb },
  { id: "methodology", label: "Methodology", icon: BookOpen },
];

const CONFIDENCE_TONE = {
  HIGH: "success",
  MEDIUM: "info",
  LOW: "warning",
  INSUFFICIENT: "neutral",
};

const SEVERITY_TONE = {
  high: "danger",
  medium: "warning",
  low: "info",
  info: "neutral",
};

const TIER_COLORS = {
  LEADER: "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300",
  AVERAGE: "bg-blue-100 text-blue-700 dark:bg-blue-500/20 dark:text-blue-300",
  LAGGING: "bg-rose-100 text-rose-700 dark:bg-rose-500/20 dark:text-rose-300",
  SINGLE_OUTLET_SCOPE: "bg-amber-100 text-amber-700 dark:bg-amber-500/20 dark:text-amber-300",
  INSUFFICIENT_DATA: "bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-300",
};

const LINE_COLORS = ["#2563eb", "#7c3aed", "#059669", "#d97706", "#dc2626", "#0891b2"];

function fmtVal(val, unit) {
  if (val === null || val === undefined) return "Unavailable";
  if (unit === "percent") return `${Number(val).toFixed(1)}%`;
  if (unit === "currency") return Number(val).toLocaleString(undefined, { maximumFractionDigits: 2 });
  if (unit === "score_0_100") return `${Number(val).toFixed(1)}/100`;
  if (unit === "ratio") return `${Number(val).toFixed(2)}x`;
  return String(val);
}

export default function CrossOutletCenter() {
  const { user } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const [activeTab, setActiveTab] = useState("overview");
  const [selectedRunId, setSelectedRunId] = useState(null);
  const [days, setDays] = useState(30);
  const [findingFilter, setFindingFilter] = useState("");
  const [compareIds, setCompareIds] = useState([]);
  const [trendMetric, setTrendMetric] = useState("revenue");

  const canAct = ["admin", "regional_manager"].includes(user?.role);

  const runsQuery = useQuery({
    queryKey: ["benchmark-runs"],
    queryFn: () => benchmarkingService.listRuns({ limit: 25 }),
  });

  const activeRunId = selectedRunId ?? runsQuery.data?.[0]?.id ?? null;

  const runDetailQuery = useQuery({
    queryKey: ["benchmark-run", activeRunId],
    queryFn: () => benchmarkingService.getRun(activeRunId),
    enabled: Boolean(activeRunId),
  });

  const compareQuery = useQuery({
    queryKey: ["benchmark-compare", activeRunId, compareIds.join(",")],
    queryFn: () => benchmarkingService.compareOutlets(activeRunId, compareIds),
    enabled: Boolean(activeRunId) && activeTab === "compare",
  });

  const findingsQuery = useQuery({
    queryKey: ["benchmark-findings", activeRunId, findingFilter],
    queryFn: () =>
      benchmarkingService.listFindings(activeRunId, findingFilter ? { finding_type: findingFilter } : {}),
    enabled: Boolean(activeRunId) && activeTab === "findings",
  });

  const trendsQuery = useQuery({
    queryKey: ["benchmark-trends", days],
    queryFn: () => benchmarkingService.getTrends({ periods: 4, bucket_days: Math.max(7, Math.min(90, days)) }),
    enabled: activeTab === "trends",
  });

  const methodologyQuery = useQuery({
    queryKey: ["benchmark-methodology"],
    queryFn: () => benchmarkingService.getMethodology(),
    enabled: activeTab === "methodology",
  });

  const createRunMutation = useMutation({
    mutationFn: () => benchmarkingService.createRun({ days }),
    onSuccess: (data) => {
      setSelectedRunId(data.id);
      setCompareIds([]);
      qc.invalidateQueries({ queryKey: ["benchmark-runs"] });
      qc.setQueryData(["benchmark-run", data.id], data);
      toast.success(`Benchmark completed across ${data.outlet_count} outlet(s).`);
    },
  });

  const recommendMutation = useMutation({
    mutationFn: (findingId) => benchmarkingService.recommendFinding(findingId),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["benchmark-findings", activeRunId] });
      toast.success(`Routed to Recommendation #${res.recommendation_id} (open for review).`);
    },
  });

  const orchestrateMutation = useMutation({
    mutationFn: (runId) => benchmarkingService.triggerOrchestration(runId),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["benchmark-run", activeRunId] });
      toast.success(`Module 7 orchestration ${res.orchestration_run_uid} (${res.orchestration_status}).`);
    },
  });

  const chartData = useMemo(() => {
    const scores = runDetailQuery.data?.scores || [];
    return scores.map((s) => ({
      name: s.outlet_name,
      Composite: s.composite_score ?? 0,
      Financial: s.financial_score ?? 0,
      Operational: s.operational_score ?? 0,
      Marketing: s.marketing_score ?? 0,
    }));
  }, [runDetailQuery.data]);

  const trendChartData = useMemo(() => {
    const t = trendsQuery.data;
    if (!t?.periods?.length) return [];
    return t.periods.map((period, idx) => {
      const row = { period: period.split("..")[1] };
      for (const s of t.series || []) {
        row[s.outlet_name] = s.points?.[idx]?.[trendMetric] ?? null;
      }
      return row;
    });
  }, [trendsQuery.data, trendMetric]);

  const toggleCompareId = (oid) => {
    setCompareIds((prev) => (prev.includes(oid) ? prev.filter((id) => id !== oid) : [...prev, oid]));
  };

  const detail = runDetailQuery.data;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Cross-Outlet Intelligence & Benchmarking"
        subtitle="Deterministic, evidence-backed performance comparisons strictly scoped to your authorized outlets"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Benchmark window days"
              value={days}
              onChange={(e) => setDays(Number(e.target.value))}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm"
            >
              <option value={7}>Last 7 days</option>
              <option value={30}>Last 30 days</option>
              <option value={60}>Last 60 days</option>
              <option value={90}>Last 90 days</option>
            </select>
            <button
              onClick={() => createRunMutation.mutate()}
              disabled={createRunMutation.isPending}
              className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-blue-600 to-purple-600 px-4 py-2 text-sm font-medium text-white shadow-md hover:opacity-95 disabled:opacity-60"
            >
              <Play size={15} />
              {createRunMutation.isPending ? "Running..." : "Run Benchmark"}
            </button>
          </div>
        }
      />

      {/* Run selector */}
      {runsQuery.data?.length > 0 && (
        <div className="flex flex-wrap items-center gap-3">
          <label className="text-xs font-medium uppercase tracking-wide text-slate-500">Snapshot:</label>
          <select
            aria-label="Select benchmark run"
            value={activeRunId ?? ""}
            onChange={(e) => {
              setSelectedRunId(Number(e.target.value));
              setCompareIds([]);
            }}
            className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5 text-sm"
          >
            {runsQuery.data.map((r) => (
              <option key={r.id} value={r.id}>
                {r.title} ({r.scope_type} · {r.outlet_count} outlets)
              </option>
            ))}
          </select>
          {detail && canAct && (
            <button
              onClick={() => orchestrateMutation.mutate(detail.id)}
              disabled={orchestrateMutation.isPending}
              className="ml-auto inline-flex items-center gap-1.5 rounded-xl border border-purple-200 dark:border-purple-500/30 bg-purple-50 dark:bg-purple-500/10 px-3 py-1.5 text-xs font-medium text-purple-700 dark:text-purple-300 hover:bg-purple-100"
            >
              <Network size={14} />
              {orchestrateMutation.isPending ? "Launching..." : "Launch M7 Orchestration"}
            </button>
          )}
        </div>
      )}

      {/* Tabs */}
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
      {runsQuery.isError && (
        <ErrorState message="Failed to load cross-outlet benchmark runs." onRetry={() => runsQuery.refetch()} />
      )}

      {/* OVERVIEW */}
      {activeTab === "overview" && !runsQuery.isLoading && !runsQuery.isError && (
        <>
          {!detail ? (
            <EmptyState
              title="No benchmark snapshots yet"
              subtitle="Run a deterministic cross-outlet benchmark to compare authorized outlets using live database records."
            />
          ) : (
            <div className="space-y-6">
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
                <KPICard label="Outlets in Scope" value={detail.outlet_count} aiNote={`Scope: ${detail.scope_type}`} icon={GitCompare} color="#2563eb" />
                <KPICard label="Ranked Peers" value={detail.ranked_count} aiNote={`Excluded: ${detail.excluded_count}`} icon={BarChart3} color="#059669" />
                <KPICard
                  label="Avg Data Completeness"
                  value={detail.data_completeness_avg != null ? `${detail.data_completeness_avg}%` : "N/A"}
                  aiNote={`Methodology ${detail.methodology_version}`}
                  icon={CheckCircle2}
                  color="#7c3aed"
                />
                <KPICard
                  label="Findings Detected"
                  value={detail.findings_count}
                  aiNote={detail.orchestration_run_id ? `Linked M7 Run #${detail.orchestration_run_id}` : "Ready for review"}
                  icon={Lightbulb}
                  color="#d97706"
                />
              </div>

              {detail.limitations_json?.length > 0 && (
                <GlassCard className="p-4 border-amber-200 dark:border-amber-500/30">
                  <div className="flex items-start gap-2 text-xs text-amber-800 dark:text-amber-200">
                    <AlertTriangle size={16} className="shrink-0 mt-0.5" />
                    <div>
                      <p className="font-semibold">Data-quality & availability disclosures (no metrics fabricated):</p>
                      <ul className="list-disc ml-4 mt-1 space-y-0.5">
                        {detail.limitations_json.map((l, i) => (
                          <li key={i}>{l}</li>
                        ))}
                      </ul>
                    </div>
                  </div>
                </GlassCard>
              )}

              <GlassCard className="p-5 overflow-x-auto">
                <h3 className="text-sm font-semibold mb-3">Outlet Rankings & Domain Scores (0–100 Normalized)</h3>
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-slate-200 dark:border-slate-800 text-left text-xs uppercase text-slate-500">
                      <th className="py-2 pr-3">Rank</th>
                      <th className="py-2 pr-3">Outlet</th>
                      <th className="py-2 pr-3">Tier</th>
                      <th className="py-2 pr-3">Composite</th>
                      <th className="py-2 pr-3">Financial</th>
                      <th className="py-2 pr-3">Operational</th>
                      <th className="py-2 pr-3">Marketing</th>
                      <th className="py-2 pr-3">Completeness</th>
                      <th className="py-2">Confidence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.scores.map((s) => (
                      <tr key={s.id} className="border-b border-slate-100 dark:border-slate-800/60">
                        <td className="py-2.5 pr-3 font-medium">{s.rank ?? "—"}</td>
                        <td className="py-2.5 pr-3">
                          <div className="font-medium">{s.outlet_name}</div>
                          <div className="text-xs text-slate-500">{s.outlet_code} · {s.region}</div>
                        </td>
                        <td className="py-2.5 pr-3">
                          <span className={`inline-block rounded-full px-2.5 py-0.5 text-xs font-medium ${TIER_COLORS[s.tier] || TIER_COLORS.INSUFFICIENT_DATA}`}>
                            {s.tier}
                          </span>
                        </td>
                        <td className="py-2.5 pr-3 font-semibold">{s.composite_score ?? "—"}</td>
                        <td className="py-2.5 pr-3">{s.financial_score ?? "—"}</td>
                        <td className="py-2.5 pr-3">{s.operational_score ?? "—"}</td>
                        <td className="py-2.5 pr-3">{s.marketing_score ?? "—"}</td>
                        <td className="py-2.5 pr-3">{s.data_completeness}%</td>
                        <td className="py-2.5"><StatusBadge label={s.confidence_level} tone={CONFIDENCE_TONE[s.confidence_level] || "info"} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </GlassCard>

              {chartData.length > 0 && (
                <GlassCard className="p-5">
                  <h3 className="text-sm font-semibold mb-3">Domain Score Comparison</h3>
                  <div className="h-72">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={chartData}>
                        <CartesianGrid strokeDasharray="3 3" opacity={0.2} />
                        <XAxis dataKey="name" tick={{ fontSize: 12 }} />
                        <YAxis domain={[0, 100]} tick={{ fontSize: 12 }} />
                        <Tooltip />
                        <Legend />
                        <Bar dataKey="Composite" fill="#2563eb" radius={[4, 4, 0, 0]} />
                        <Bar dataKey="Financial" fill="#059669" radius={[4, 4, 0, 0]} />
                        <Bar dataKey="Operational" fill="#7c3aed" radius={[4, 4, 0, 0]} />
                        <Bar dataKey="Marketing" fill="#d97706" radius={[4, 4, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </GlassCard>
              )}
            </div>
          )}
        </>
      )}

      {/* COMPARE */}
      {activeTab === "compare" && (
        <GlassCard className="p-5 space-y-4 overflow-x-auto">
          {!detail ? (
            <EmptyState title="Select or run a benchmark first" subtitle="Outlet comparison requires a completed benchmark snapshot." />
          ) : compareQuery.isLoading ? (
            <CardSkeleton />
          ) : compareQuery.isError ? (
            <ErrorState message="Failed to load comparison matrix." onRetry={() => compareQuery.refetch()} />
          ) : (
            <>
              <div className="flex flex-wrap gap-2">
                {detail.scores.map((s) => {
                  const selected = compareIds.length === 0 || compareIds.includes(s.outlet_id);
                  return (
                    <button
                      key={s.outlet_id}
                      onClick={() => toggleCompareId(s.outlet_id)}
                      className={`rounded-full px-3 py-1 text-xs font-medium border ${
                        selected
                          ? "bg-blue-50 border-blue-300 text-blue-700 dark:bg-blue-500/20 dark:text-blue-200"
                          : "border-slate-200 text-slate-500 dark:border-slate-700"
                      }`}
                    >
                      {s.outlet_name}
                    </button>
                  );
                })}
              </div>
              <table className="w-full text-xs">
                <thead>
                  <tr className="border-b border-slate-200 dark:border-slate-800 text-left uppercase text-slate-500">
                    <th className="py-2 pr-3">Metric</th>
                    <th className="py-2 pr-3">Type</th>
                    {(compareQuery.data?.outlets || []).map((o) => (
                      <th key={o.outlet_id} className="py-2 pr-3">{o.outlet_name}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {(compareQuery.data?.metrics || []).map((m) => (
                    <tr key={m.metric_key} className="border-b border-slate-100 dark:border-slate-800/60">
                      <td className="py-2 pr-3">
                        <div className="font-medium text-slate-900 dark:text-white">{m.label}</div>
                        <div className="text-[11px] text-slate-500">{m.domain} · {m.direction.replaceAll("_", " ")}</div>
                      </td>
                      <td className="py-2 pr-3">
                        <span className="rounded bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 text-[10px] uppercase">
                          {m.observation_kind}
                        </span>
                      </td>
                      {m.outlets.map((entry) => (
                        <td key={entry.outlet_id} className="py-2 pr-3">
                          <div className="font-medium">{fmtVal(entry.raw_value, m.unit)}</div>
                          <div className="text-[10px] text-slate-500">
                            {entry.normalized_score != null ? `norm ${entry.normalized_score}` : entry.reason || "—"}
                            {entry.outlier_flag ? ` · ${entry.outlier_flag}` : ""}
                          </div>
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </GlassCard>
      )}

      {/* TRENDS */}
      {activeTab === "trends" && (
        <GlassCard className="p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-sm font-semibold">Multi-Period Performance Trends</h3>
            <select
              value={trendMetric}
              onChange={(e) => setTrendMetric(e.target.value)}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-1.5 text-sm"
            >
              <option value="revenue">Revenue</option>
              <option value="gross_margin_pct">Gross Margin %</option>
              <option value="inventory_health_pct">Inventory In-Stock %</option>
              <option value="attendance_rate_pct">Attendance Rate %</option>
            </select>
          </div>
          {trendsQuery.isLoading ? (
            <CardSkeleton />
          ) : trendsQuery.isError ? (
            <ErrorState message="Failed to load trends." onRetry={() => trendsQuery.refetch()} />
          ) : trendChartData.length === 0 ? (
            <EmptyState title="No trend data available" subtitle="No authorized active outlets found." />
          ) : (
            <div className="h-80">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={trendChartData}>
                  <CartesianGrid strokeDasharray="3 3" opacity={0.2} />
                  <XAxis dataKey="period" tick={{ fontSize: 12 }} />
                  <YAxis tick={{ fontSize: 12 }} />
                  <Tooltip />
                  <Legend />
                  {(trendsQuery.data?.series || []).map((s, idx) => (
                    <Line
                      key={s.outlet_id}
                      type="monotone"
                      dataKey={s.outlet_name}
                      stroke={LINE_COLORS[idx % LINE_COLORS.length]}
                      strokeWidth={2}
                      connectNulls={false}
                    />
                  ))}
                </LineChart>
              </ResponsiveContainer>
            </div>
          )}
        </GlassCard>
      )}

      {/* FINDINGS */}
      {activeTab === "findings" && (
        <div className="space-y-4">
          <div className="flex flex-wrap gap-2">
            {["", "GAP", "BEST_PRACTICE", "CONFLICT", "OUTLIER", "DATA_QUALITY"].map((ft) => (
              <button
                key={ft || "ALL"}
                onClick={() => setFindingFilter(ft)}
                className={`rounded-full px-3 py-1 text-xs font-medium border ${
                  findingFilter === ft
                    ? "bg-blue-600 text-white border-blue-600"
                    : "border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300"
                }`}
              >
                {ft || "ALL"}
              </button>
            ))}
          </div>
          {!detail ? (
            <EmptyState title="No benchmark run selected" subtitle="Run a benchmark to detect cross-outlet findings." />
          ) : findingsQuery.isLoading ? (
            <CardSkeleton />
          ) : findingsQuery.isError ? (
            <ErrorState message="Failed to load findings." onRetry={() => findingsQuery.refetch()} />
          ) : (findingsQuery.data || []).length === 0 ? (
            <EmptyState title="No findings match this filter" subtitle="No cross-outlet gaps, conflicts, or outliers detected for the selected filter." />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {findingsQuery.data.map((f) => (
                <GlassCard key={f.id} className="p-4 space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="rounded-full bg-slate-100 dark:bg-slate-800 px-2 py-0.5 text-[11px] font-medium">
                      {f.finding_type} · {f.domain}
                    </span>
                    <StatusBadge label={f.severity} tone={SEVERITY_TONE[f.severity] || "info"} />
                  </div>
                  <h4 className="font-semibold text-sm">{f.title}</h4>
                  <p className="text-xs text-slate-600 dark:text-slate-400">{f.explanation}</p>
                  <div className="flex items-center justify-between pt-2 border-t border-slate-100 dark:border-slate-800 text-xs">
                    <span className="text-slate-500">Kind: {f.observation_kind}</span>
                    {f.recommendation_id ? (
                      <span className="inline-flex items-center gap-1 text-emerald-600 font-medium">
                        <CheckCircle2 size={13} /> Recommendation #{f.recommendation_id}
                      </span>
                    ) : canAct ? (
                      <button
                        onClick={() => recommendMutation.mutate(f.id)}
                        disabled={recommendMutation.isPending}
                        className="rounded-lg bg-blue-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-blue-700"
                      >
                        Route to Recommendation
                      </button>
                    ) : (
                      <span className="text-slate-400">{f.status}</span>
                    )}
                  </div>
                </GlassCard>
              ))}
            </div>
          )}
        </div>
      )}

      {/* METHODOLOGY */}
      {activeTab === "methodology" && (
        <div className="space-y-4">
          {methodologyQuery.isLoading ? (
            <CardSkeleton />
          ) : methodologyQuery.isError ? (
            <ErrorState message="Failed to load methodology." onRetry={() => methodologyQuery.refetch()} />
          ) : (
            methodologyQuery.data && (
              <>
                <GlassCard className="p-5 space-y-2 text-sm">
                  <h3 className="font-semibold">Methodology {methodologyQuery.data.methodology_version}</h3>
                  <p className="text-xs text-slate-600 dark:text-slate-400">
                    {methodologyQuery.data.normalization.outlier_protection}
                  </p>
                  <p className="text-xs text-slate-600 dark:text-slate-400">
                    {methodologyQuery.data.normalization.missing_data_rule}
                  </p>
                  <div className="grid grid-cols-3 gap-3 pt-2">
                    {Object.entries(methodologyQuery.data.default_domain_weights).map(([d, w]) => (
                      <div key={d} className="rounded-xl bg-slate-50 dark:bg-slate-800/50 p-3">
                        <div className="text-xs uppercase text-slate-500">{d}</div>
                        <div className="text-lg font-semibold">{Math.round(w * 100)}%</div>
                      </div>
                    ))}
                  </div>
                </GlassCard>
                <GlassCard className="p-5 overflow-x-auto">
                  <h3 className="font-semibold text-sm mb-3">Metric Definitions & Provenance</h3>
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="border-b border-slate-200 dark:border-slate-800 text-left uppercase text-slate-500">
                        <th className="py-2 pr-3">Metric</th>
                        <th className="py-2 pr-3">Domain</th>
                        <th className="py-2 pr-3">Weight</th>
                        <th className="py-2 pr-3">Kind</th>
                        <th className="py-2">Formula</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(methodologyQuery.data.metrics).map(([k, spec]) => (
                        <tr key={k} className="border-b border-slate-100 dark:border-slate-800/60">
                          <td className="py-2 pr-3 font-medium">{spec.label}</td>
                          <td className="py-2 pr-3">{spec.domain}</td>
                          <td className="py-2 pr-3">{Math.round(spec.default_weight * 100)}%</td>
                          <td className="py-2 pr-3">{spec.observation_kind}</td>
                          <td className="py-2 font-mono text-[11px]">{spec.formula}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </GlassCard>
                <GlassCard className="p-5">
                  <h3 className="font-semibold text-sm mb-2">Explicitly Unavailable Metrics</h3>
                  <ul className="space-y-1.5 text-xs text-slate-600 dark:text-slate-400">
                    {methodologyQuery.data.unavailable_metrics.map((u) => (
                      <li key={u.metric_key}>
                        <strong className="text-slate-900 dark:text-white">{u.metric_key}:</strong> {u.reason}
                      </li>
                    ))}
                  </ul>
                </GlassCard>
              </>
            )
          )}
        </div>
      )}
    </div>
  );
}
