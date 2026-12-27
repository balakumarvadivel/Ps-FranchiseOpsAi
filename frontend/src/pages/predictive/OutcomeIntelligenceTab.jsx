import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { AlertTriangle, RefreshCw, Target } from "lucide-react";

import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, EmptyState, ErrorState } from "../../components/common/States";
import { useToast } from "../../context/ToastContext";
import { predictiveService } from "../../services/predictiveService";
import { currency } from "../../utils/formatters";

const outcomeTone = {
  positive_observed_outcome: "success",
  negative_observed_outcome: "danger",
  no_material_change: "info",
  measuring: "warning",
  awaiting_follow_up: "info",
  inconclusive: "warning",
  insufficient_data: "info",
  measurement_error: "danger",
};

const sustainedTone = {
  sustained_improvement: "success",
  reversed_improvement: "danger",
  persistent_decline: "danger",
  mixed_or_flat: "warning",
  insufficient_history: "info",
};

const fmtNum = (v, unit) => {
  if (v === null || v === undefined) return "n/a";
  if (unit === "wape_pct") return `${Number(v).toFixed(2)}%`;
  if (unit === "currency") return currency(Number(v));
  return Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 });
};

export default function OutcomeIntelligenceTab({ outletId }) {
  const toast = useToast();
  const queryClient = useQueryClient();
  const scopedParams = outletId ? { outlet_id: Number(outletId) } : {};

  const [statusFilter, setStatusFilter] = useState("");
  const [selectedOutcomeId, setSelectedOutcomeId] = useState(null);
  const [startRecId, setStartRecId] = useState("");
  const [startWindow, setStartWindow] = useState("initial");
  const [startFreq, setStartFreq] = useState("daily");

  const effQ = useQuery({
    queryKey: ["predictive", "outcomes", "effectiveness", outletId],
    queryFn: () => predictiveService.outcomeEffectiveness(scopedParams),
  });

  const recsQ = useQuery({
    queryKey: ["predictive", "prescriptive", "recs-for-outcome", outletId],
    queryFn: () => predictiveService.prescriptiveRecs({ ...scopedParams, limit: 100 }),
  });

  const outsQ = useQuery({
    queryKey: ["predictive", "outcomes", "list", outletId, statusFilter],
    queryFn: () =>
      predictiveService.outcomes({
        ...scopedParams,
        ...(statusFilter ? { status: statusFilter } : {}),
        limit: 50,
      }),
  });

  const sustainedQ = useQuery({
    queryKey: ["predictive", "outcomes", "sustained", outletId],
    queryFn: () => predictiveService.sustainedHistory({ ...scopedParams, limit: 50 }),
  });

  const activeId = selectedOutcomeId || outsQ.data?.items?.[0]?.id || null;
  const detailQ = useQuery({
    queryKey: ["predictive", "outcomes", "detail", activeId],
    queryFn: () => predictiveService.outcomeDetail(activeId),
    enabled: Boolean(activeId),
  });

  const invalidateOutcomes = () => {
    queryClient.invalidateQueries({ queryKey: ["predictive", "outcomes"] });
  };

  const startMut = useMutation({
    mutationFn: () =>
      predictiveService.startOutcome({
        recommendation_id: Number(startRecId),
        window_label: startWindow,
        frequency: startFreq,
      }),
    onSuccess: (res) => {
      setSelectedOutcomeId(res.outcome.id);
      invalidateOutcomes();
      toast.success(
        res.created
          ? `Outcome measurement started (${res.outcome.outcome_status}).`
          : "Outcome record already exists for this recommendation and window."
      );
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Couldn't start outcome measurement."),
  });

  const refreshMut = useMutation({
    mutationFn: () => predictiveService.refreshOutcomes(scopedParams),
    onSuccess: (res) => {
      invalidateOutcomes();
      toast.success(`Refreshed ${res.refreshed_count} outcome measurement(s).`);
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Refresh failed."),
  });

  const evalSustainedMut = useMutation({
    mutationFn: (recId) => predictiveService.evaluateSustainedImpact(recId),
    onSuccess: (res) => {
      invalidateOutcomes();
      toast.success(`Sustained impact status: ${res.sustained_status}.`);
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Couldn't evaluate sustained impact."),
  });

  const eff = effQ.data;
  const overall = eff?.overall || {};
  const statusCounts = useMemo(() => eff?.outcome_status_counts || {}, [eff?.outcome_status_counts]);
  const distData = useMemo(() => {
    return Object.entries(statusCounts).map(([k, v]) => ({
      name: k.replaceAll("_", " "),
      count: v,
    }));
  }, [statusCounts]);

  const recs = recsQ.data?.items || [];
  const chosenRecId = startRecId || (recs[0]?.id ? String(recs[0].id) : "");

  return (
    <div className="space-y-5">
      <div className="rounded-xl border border-amber-300/60 bg-amber-50/70 dark:bg-amber-950/25 dark:border-amber-800/50 p-3 text-xs text-amber-900 dark:text-amber-200 flex items-start gap-2">
        <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
        <div>
          <span className="font-semibold">Observed pre/post tracking only — NOT proven causal impact.</span>{" "}
          Unmeasured recommendations are excluded from positive-rate denominators and never counted as failures.
          Missing sales or inventory snapshots are never treated as confirmed zero.
        </div>
      </div>

      {/* Overview KPI strip */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-3">
        {[
          { label: "Awaiting Follow-Up", value: statusCounts.awaiting_follow_up || 0 },
          { label: "Measuring", value: statusCounts.measuring || 0 },
          { label: "Positive Observed", value: statusCounts.positive_observed_outcome || 0 },
          { label: "Negative Observed", value: statusCounts.negative_observed_outcome || 0 },
          { label: "Inconclusive", value: statusCounts.inconclusive || 0 },
          { label: "Insufficient Data", value: statusCounts.insufficient_data || 0 },
        ].map((k) => (
          <div key={k.label} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
            <p className="text-[11px] text-slate-400">{k.label}</p>
            <p className="text-xl font-bold text-slate-800 dark:text-slate-100 tabular-nums mt-0.5">{k.value}</p>
          </div>
        ))}
      </div>

      {/* Start / Refresh Controls */}
      <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3.5 flex flex-wrap items-end gap-3 text-xs">
        <div className="min-w-[240px] flex-1">
          <label className="block text-[11px] text-slate-400 mb-1">Recommendation</label>
          <select
            value={chosenRecId}
            onChange={(e) => setStartRecId(e.target.value)}
            className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5"
          >
            {recs.length === 0 ? (
              <option value="">No recommendations available</option>
            ) : (
              recs.map((r) => (
                <option key={r.id} value={r.id}>
                  #{r.id} · {r.category} · {r.title}
                </option>
              ))
            )}
          </select>
        </div>
        <div>
          <label className="block text-[11px] text-slate-400 mb-1">Window</label>
          <select
            value={startWindow}
            onChange={(e) => setStartWindow(e.target.value)}
            className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5"
          >
            <option value="initial">initial (7d)</option>
            <option value="intermediate">intermediate (14d)</option>
            <option value="long_term">long_term (30d)</option>
          </select>
        </div>
        <div>
          <label className="block text-[11px] text-slate-400 mb-1">Frequency</label>
          <select
            value={startFreq}
            onChange={(e) => setStartFreq(e.target.value)}
            className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5"
          >
            <option value="daily">daily</option>
            <option value="weekly">weekly</option>
          </select>
        </div>
        <button
          type="button"
          disabled={!chosenRecId || startMut.isPending}
          onClick={() => {
            if (!startRecId && chosenRecId) setStartRecId(chosenRecId);
            startMut.mutate();
          }}
          className="inline-flex items-center gap-1.5 rounded-lg bg-brand-600 text-white px-3 py-1.5 font-medium hover:bg-brand-700 disabled:opacity-50"
        >
          <Target className="w-3.5 h-3.5" />
          Start Measurement
        </button>
        <button
          type="button"
          disabled={refreshMut.isPending}
          onClick={() => refreshMut.mutate()}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 dark:border-slate-700 px-3 py-1.5 font-medium hover:bg-slate-50 dark:hover:bg-slate-800 disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${refreshMut.isPending ? "animate-spin" : ""}`} />
          Refresh Measurements
        </button>
      </div>

      {/* Outcome List + Detail */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Tracked Recommendation Outcomes</p>
            <select
              aria-label="Filter outcome status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="text-[11px] rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1"
            >
              <option value="">All statuses</option>
              <option value="awaiting_follow_up">awaiting_follow_up</option>
              <option value="measuring">measuring</option>
              <option value="positive_observed_outcome">positive_observed_outcome</option>
              <option value="negative_observed_outcome">negative_observed_outcome</option>
              <option value="no_material_change">no_material_change</option>
              <option value="inconclusive">inconclusive</option>
              <option value="insufficient_data">insufficient_data</option>
            </select>
          </div>

          {outsQ.isLoading ? (
            <CardSkeleton />
          ) : outsQ.isError ? (
            <ErrorState message="Couldn't load outcome measurements." onRetry={outsQ.refetch} />
          ) : (outsQ.data?.items || []).length === 0 ? (
            <EmptyState
              title="No recommendation outcomes tracked yet"
              subtitle="Start measurement on a prescriptive recommendation above to compare baseline vs completed follow-up windows."
            />
          ) : (
            <div className="space-y-2">
              {outsQ.data.items.map((o) => (
                <button
                  key={o.id}
                  type="button"
                  onClick={() => setSelectedOutcomeId(o.id)}
                  className={`w-full text-left rounded-xl border p-3 text-xs transition ${
                    o.id === activeId
                      ? "border-brand-500 bg-brand-50/40 dark:bg-brand-950/20"
                      : "border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-slate-800 dark:text-slate-100">
                      Rec #{o.recommendation_id} · {o.window_label} ({o.frequency})
                    </span>
                    <StatusBadge label={o.outcome_status} tone={outcomeTone[o.outcome_status] || "info"} />
                  </div>
                  <p className="text-[11px] text-slate-500 mt-1 tabular-nums">
                    {o.metric_name}: {fmtNum(o.baseline_metric, o.metric_unit)} → {fmtNum(o.followup_metric, o.metric_unit)}
                    {o.pct_change != null ? ` (${Number(o.pct_change) >= 0 ? "+" : ""}${Number(o.pct_change).toFixed(2)}%)` : ""}
                    {" · "}completeness {Number(o.data_completeness_pct || 0).toFixed(0)}%
                  </p>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="space-y-2.5">
          <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Outcome Detail & Expected vs Observed</p>
          {!activeId ? (
            <EmptyState title="Select an outcome to inspect" subtitle="Details show evidence completeness, expected-vs-observed comparison, and attribution limits." />
          ) : detailQ.isLoading ? (
            <CardSkeleton />
          ) : detailQ.isError ? (
            <ErrorState message="Couldn't load outcome detail." onRetry={detailQ.refetch} />
          ) : detailQ.data?.outcome ? (() => {
            const d = detailQ.data.outcome;
            const rec = detailQ.data.recommendation;
            const cmp = d.impact_comparison || {};
            return (
              <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 text-xs space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p className="font-semibold text-slate-800 dark:text-slate-100">
                      {rec?.title || `Recommendation #${d.recommendation_id}`}
                    </p>
                    <p className="text-[11px] text-slate-400">
                      {d.outcome_type} · {d.window_label} · outlet: {d.outlet_id ?? "network"}
                    </p>
                  </div>
                  <StatusBadge label={d.outcome_status} tone={outcomeTone[d.outcome_status] || "info"} />
                </div>

                <div className="grid grid-cols-2 gap-2 rounded-lg bg-slate-50 dark:bg-slate-900/50 p-2.5 tabular-nums">
                  <div>
                    <p className="text-[10px] text-slate-400">Baseline ({d.baseline_start} → {d.baseline_end})</p>
                    <p className="font-semibold">{fmtNum(d.baseline_metric, d.metric_unit)} ({d.baseline_obs_count} obs)</p>
                  </div>
                  <div>
                    <p className="text-[10px] text-slate-400">Follow-up ({d.followup_start} → {d.followup_end})</p>
                    <p className="font-semibold">{fmtNum(d.followup_metric, d.metric_unit)} ({d.followup_obs_count} obs)</p>
                  </div>
                  <div>
                    <p className="text-[10px] text-slate-400">Absolute Change</p>
                    <p className="font-semibold">{fmtNum(d.absolute_change, d.metric_unit)}</p>
                  </div>
                  <div>
                    <p className="text-[10px] text-slate-400">% Change / Completeness</p>
                    <p className="font-semibold">
                      {d.pct_change != null ? `${Number(d.pct_change).toFixed(2)}%` : "n/a"} · {Number(d.data_completeness_pct || 0).toFixed(0)}%
                    </p>
                  </div>
                </div>

                <div className="space-y-1">
                  <p className="font-medium text-slate-700 dark:text-slate-200">
                    Expected vs Observed ({cmp.status || "unavailable"})
                  </p>
                  <p className="text-slate-500">{cmp.explanation || "No numeric expected impact recorded."}</p>
                </div>

                {d.missing_data_note && (
                  <p className="text-amber-700 dark:text-amber-300 text-[11px]">{d.missing_data_note}</p>
                )}
                <p className="text-[11px] text-slate-400 italic">{d.attribution_limitation}</p>

                <button
                  type="button"
                  disabled={evalSustainedMut.isPending}
                  onClick={() => evalSustainedMut.mutate(d.recommendation_id)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 dark:border-slate-700 px-2.5 py-1 text-[11px] font-medium hover:bg-slate-50 dark:hover:bg-slate-800"
                >
                  Evaluate Sustained Impact
                </button>
              </div>
            );
          })() : null}
        </div>
      </div>

      {/* Effectiveness Dashboard */}
      <div className="space-y-3 pt-2 border-t border-slate-200 dark:border-slate-800">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Effectiveness Breakdown & Denominators</p>
          <p className="text-[11px] text-slate-400 tabular-nums">
            Generated: {overall.generated_count ?? 0} · Accepted: {overall.accepted_count ?? 0} · Completed: {overall.completed_count ?? 0}
            {" · "}Measurable: {overall.measurable_count ?? 0} · Positive rate (of measurable):{" "}
            {overall.positive_rate_of_measurable_pct != null ? `${overall.positive_rate_of_measurable_pct}%` : "n/a"}
          </p>
        </div>

        {effQ.isLoading ? (
          <CardSkeleton />
        ) : effQ.isError ? (
          <ErrorState message="Couldn't load effectiveness analytics." onRetry={effQ.refetch} />
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
              <p className="text-[11px] font-medium text-slate-500 mb-2">Outcome Status Distribution</p>
              {distData.length === 0 ? (
                <EmptyState title="No outcome distribution yet" />
              ) : (
                <div className="h-[220px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={distData}>
                      <CartesianGrid strokeDasharray="3 3" strokeOpacity={0.2} />
                      <XAxis dataKey="name" tick={{ fontSize: 10 }} />
                      <YAxis allowDecimals={false} tick={{ fontSize: 10 }} />
                      <Tooltip />
                      <Bar dataKey="count" fill="#2563eb" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </div>

            <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 overflow-x-auto">
              <p className="text-[11px] font-medium text-slate-500 mb-2">Category Breakdown (Unmeasured Excluded from Rate)</p>
              <table className="w-full text-[11px] min-w-[420px]">
                <thead>
                  <tr className="text-left text-slate-400 border-b border-slate-200 dark:border-slate-800">
                    <th className="py-1.5 pr-2">Category</th>
                    <th className="py-1.5 pr-2">Gen</th>
                    <th className="py-1.5 pr-2">Done</th>
                    <th className="py-1.5 pr-2">Meas.</th>
                    <th className="py-1.5 pr-2">Cov.</th>
                    <th className="py-1.5 pr-2">Pos / Neg</th>
                    <th className="py-1.5">Pos Rate*</th>
                  </tr>
                </thead>
                <tbody>
                  {(eff?.by_category || []).map((c) => (
                    <tr key={c.key} className="border-b border-slate-100 dark:border-slate-800/60 tabular-nums">
                      <td className="py-1.5 pr-2 font-medium">{c.key}</td>
                      <td className="py-1.5 pr-2">{c.generated_count}</td>
                      <td className="py-1.5 pr-2">{c.completed_count}</td>
                      <td className="py-1.5 pr-2">{c.measurable_count}</td>
                      <td className="py-1.5 pr-2">{c.measurement_coverage_pct != null ? `${c.measurement_coverage_pct}%` : "n/a"}</td>
                      <td className="py-1.5 pr-2">{c.positive_count} / {c.negative_count}</td>
                      <td className="py-1.5">{c.positive_rate_of_measurable_pct != null ? `${c.positive_rate_of_measurable_pct}%` : "n/a"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="text-[10px] text-slate-400 mt-1.5">*Denominator = measurable outcomes only (excludes awaiting/inconclusive/insufficient_data).</p>
            </div>
          </div>
        )}

        {(eff?.advisory_learning_signals || []).length > 0 && (
          <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 text-xs space-y-1">
            <p className="font-semibold text-slate-700 dark:text-slate-200">Advisory Learning Signals (No Auto-Changes)</p>
            {eff.advisory_learning_signals.map((s, idx) => (
              <p key={idx} className="text-slate-500">• {s.message}</p>
            ))}
          </div>
        )}
      </div>

      {/* Sustained Impact History */}
      <div className="space-y-2 pt-2 border-t border-slate-200 dark:border-slate-800">
        <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Sustained Impact & Reversal Monitoring</p>
        {sustainedQ.isLoading ? (
          <CardSkeleton />
        ) : (sustainedQ.data?.items || []).length === 0 ? (
          <EmptyState
            title="No sustained impact assessments yet"
            subtitle="Requires at least 2 elapsed non-overlapping follow-up windows before claiming sustained improvement."
          />
        ) : (
          <div className="space-y-2 text-xs">
            {sustainedQ.data.items.map((a) => (
              <div key={a.id} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 flex flex-wrap items-start justify-between gap-2">
                <div>
                  <p className="font-semibold text-slate-800 dark:text-slate-100">
                    Rec #{a.recommendation_id} · {a.windows_evaluated} measurable window(s)
                    {a.reversal_detected ? " · REVERSAL DETECTED" : ""}
                  </p>
                  <p className="text-slate-500">{a.advisory_feedback_note}</p>
                  {a.missing_history_note && <p className="text-[11px] text-amber-700 dark:text-amber-300 mt-0.5">{a.missing_history_note}</p>}
                </div>
                <StatusBadge label={a.sustained_status} tone={sustainedTone[a.sustained_status] || "info"} />
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
