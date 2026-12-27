import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  Brain,
  CheckCircle2,
  FlaskConical,
  GitBranch,
  Play,
  Scale,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";

import { GlassCard } from "../common/GlassCard";
import { StatusBadge } from "../common/StatusBadge";
import { CardSkeleton, EmptyState, ErrorState } from "../common/States";
import { intelligenceService } from "../../services/intelligenceService";
import { outletService } from "../../services/outletService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { priorityTone } from "../../utils/formatters";

const AGENT_OPTIONS = [
  { key: "outlet_performance", label: "Outlet Performance" },
  { key: "inventory", label: "Inventory" },
  { key: "workforce", label: "Workforce" },
  { key: "marketing", label: "Marketing" },
  { key: "audit", label: "Audit & Compliance" },
];

const TABS = [
  { id: "investigations", label: "Investigations & Collaboration", icon: GitBranch },
  { id: "decisions", label: "Decision Reports & Outcomes", icon: Scale },
  { id: "autonomy", label: "Controlled Autonomy & Dry-Run", icon: ShieldCheck },
];

export function IntelligenceOperationsHub() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const queryClient = useQueryClient();
  const toast = useToast();

  const [tab, setTab] = useState("investigations");
  const [selectedRef, setSelectedRef] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [outletId, setOutletId] = useState("");
  const [objective, setObjective] = useState("Cross-domain operational health and constraint review");
  const [selectedAgents, setSelectedAgents] = useState(AGENT_OPTIONS.map((a) => a.key));

  // Dry-run simulator state
  const [simActionType, setSimActionType] = useState("inventory_status_update");
  const [simOutletId, setSimOutletId] = useState("");
  const [simPayloadText, setSimPayloadText] = useState('{"inventory_id": 1, "warehouse_status": "low_stock"}');
  const [simResult, setSimResult] = useState(null);
  const [haltReason, setHaltReason] = useState("Operational safety pause requested by admin");

  const dashQ = useQuery({ queryKey: ["intelligence", "dashboard"], queryFn: intelligenceService.dashboard });
  const outletsQ = useQuery({ queryKey: ["outlets", "list"], queryFn: () => outletService.list() });
  const invListQ = useQuery({
    queryKey: ["intelligence", "investigations", statusFilter],
    queryFn: () => intelligenceService.listInvestigations({ ...(statusFilter ? { status: statusFilter } : {}), limit: 25 }),
  });
  const detailQ = useQuery({
    queryKey: ["intelligence", "investigation", selectedRef],
    queryFn: () => intelligenceService.getInvestigation(selectedRef),
    enabled: !!selectedRef,
  });
  const reportsQ = useQuery({
    queryKey: ["intelligence", "decision-reports"],
    queryFn: () => intelligenceService.listDecisionReports({ limit: 20 }),
    enabled: tab === "decisions",
  });
  const outcomesQ = useQuery({
    queryKey: ["intelligence", "outcomes"],
    queryFn: () => intelligenceService.listOutcomes(),
    enabled: tab === "decisions",
  });
  const autonomyQ = useQuery({
    queryKey: ["intelligence", "autonomy"],
    queryFn: intelligenceService.autonomyStatus,
    enabled: tab === "autonomy",
  });

  const launchMutation = useMutation({
    mutationFn: () =>
      intelligenceService.createInvestigation({
        objective,
        outlet_id: outletId ? Number(outletId) : null,
        participating_agents: selectedAgents,
      }),
    onSuccess: (created) => {
      toast.success("Collaborative investigation completed.");
      setSelectedRef(created.investigation_id);
      queryClient.invalidateQueries({ queryKey: ["intelligence"] });
    },
    onError: (err) => toast.error(err?.response?.data?.detail || "Failed to launch investigation."),
  });

  const reportMutation = useMutation({
    mutationFn: (ref) => intelligenceService.generateDecisionReport(ref),
    onSuccess: () => {
      toast.success("Decision report generated.");
      queryClient.invalidateQueries({ queryKey: ["intelligence"] });
    },
    onError: (err) => toast.error(err?.response?.data?.detail || "Failed to generate report."),
  });

  const simMutation = useMutation({
    mutationFn: () => {
      let parsed = {};
      try {
        parsed = JSON.parse(simPayloadText);
      } catch {
        throw new Error("Payload must be valid JSON.");
      }
      return intelligenceService.simulateAction({
        action_type: simActionType,
        outlet_id: simOutletId ? Number(simOutletId) : null,
        payload: parsed,
      });
    },
    onSuccess: (res) => setSimResult(res),
    onError: (err) => toast.error(err?.response?.data?.detail || err.message || "Simulation failed."),
  });

  const haltMutation = useMutation({
    mutationFn: (halted) => intelligenceService.setEmergencySwitch(halted, haltReason),
    onSuccess: () => {
      toast.success("Emergency switch updated.");
      queryClient.invalidateQueries({ queryKey: ["intelligence"] });
    },
    onError: (err) => toast.error(err?.response?.data?.detail || "Unable to update switch."),
  });

  const toggleAgent = (key) => {
    setSelectedAgents((prev) =>
      prev.includes(key) ? (prev.length > 1 ? prev.filter((k) => k !== key) : prev) : [...prev, key]
    );
  };

  const dash = dashQ.data;
  const items = invListQ.data?.items || [];

  return (
    <div className="space-y-5">
      <GlassCard className="p-5">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3 mb-4">
          <div>
            <div className="flex items-center gap-2">
              <Brain size={17} className="text-indigo-500" />
              <h2 className="font-semibold text-slate-900 dark:text-white">Multi-Agent Intelligence & Governance Hub</h2>
            </div>
            <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
              Persistent collaborative investigations, evidence provenance, deterministic conflict resolution, decision outcomes, and dry-run safety controls.
            </p>
          </div>
          {dash && (
            <div className="flex flex-wrap items-center gap-2 text-[11px]">
              <span className="px-2.5 py-1 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 font-medium">
                {dash.provider?.status_label || "Deterministic mode — external LLM disabled"}
              </span>
              <span className="px-2.5 py-1 rounded-full bg-emerald-50 dark:bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 font-medium">
                Autonomy: {dash.autonomy_mode}
              </span>
              {dash.emergency_halted && (
                <span className="px-2.5 py-1 rounded-full bg-rose-100 dark:bg-rose-500/20 text-rose-700 dark:text-rose-300 font-semibold">
                  EMERGENCY HALT ACTIVE
                </span>
              )}
            </div>
          )}
        </div>

        {dashQ.isError && (
          <div className="mb-4">
            <ErrorState message="Couldn't load intelligence dashboard summary." onRetry={dashQ.refetch} />
          </div>
        )}
        {dash && (
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3 mb-5">
            {[
              { label: "Active", value: dash.investigations_active },
              { label: "Completed", value: dash.investigations_completed },
              { label: "Failed", value: dash.investigations_failed },
              { label: "Findings", value: dash.findings_total },
              { label: "Evidence Items", value: dash.evidence_total },
              { label: "Conflicts", value: dash.conflicts_total },
            ].map((kpi) => (
              <div key={kpi.label} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                <p className="text-[11px] text-slate-400">{kpi.label}</p>
                <p className="text-lg font-semibold text-slate-900 dark:text-white tabular-nums">{kpi.value}</p>
              </div>
            ))}
          </div>
        )}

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

        {tab === "investigations" && (
          <div className="space-y-5">
            <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 space-y-3">
              <p className="text-xs font-semibold text-slate-700 dark:text-slate-200 flex items-center gap-1.5">
                <Play size={13} className="text-blue-500" /> Run Collaborative Investigation
              </p>
              <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                <input
                  value={objective}
                  onChange={(e) => setObjective(e.target.value)}
                  placeholder="Investigation objective..."
                  className="md:col-span-2 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                />
                <select
                  value={outletId}
                  onChange={(e) => setOutletId(e.target.value)}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                >
                  <option value="">All authorized outlets (admin)</option>
                  {(outletsQ.data || []).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
                </select>
                <button
                  onClick={() => launchMutation.mutate()}
                  disabled={launchMutation.isPending || objective.trim().length < 5}
                  className="px-3 py-2 rounded-lg text-xs font-medium text-white bg-gradient-to-r from-blue-600 to-purple-600 disabled:opacity-50"
                >
                  {launchMutation.isPending ? "Investigating..." : "Launch Investigation"}
                </button>
              </div>
              <div className="flex flex-wrap gap-2">
                {AGENT_OPTIONS.map((a) => (
                  <label key={a.key} className="inline-flex items-center gap-1.5 text-[11px] text-slate-600 dark:text-slate-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={selectedAgents.includes(a.key)}
                      onChange={() => toggleAgent(a.key)}
                      className="rounded border-slate-300"
                    />
                    {a.label}
                  </label>
                ))}
              </div>
            </div>

            <div className="flex items-center justify-between gap-2">
              <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Investigation Explorer</p>
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5"
              >
                <option value="">All statuses</option>
                <option value="completed">Completed</option>
                <option value="investigating">Investigating</option>
                <option value="failed">Failed</option>
                <option value="cancelled">Cancelled</option>
              </select>
            </div>

            {invListQ.isLoading ? <CardSkeleton /> : invListQ.isError ? (
              <ErrorState message="Couldn't load investigations." onRetry={invListQ.refetch} />
            ) : items.length === 0 ? (
              <EmptyState title="No investigations yet" subtitle="Launch a collaborative investigation above to collect real findings and evidence." />
            ) : (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                <div className="space-y-2 max-h-[420px] overflow-y-auto pr-1">
                  {items.map((inv) => (
                    <button
                      key={inv.investigation_id}
                      onClick={() => setSelectedRef(inv.investigation_id)}
                      className={`w-full text-left rounded-xl border p-3 transition-all ${
                        selectedRef === inv.investigation_id
                          ? "border-blue-400 bg-blue-50/50 dark:bg-blue-500/10"
                          : "border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2 mb-1">
                        <StatusBadge label={inv.status} tone={inv.status === "completed" ? "success" : inv.status === "failed" ? "danger" : "info"} />
                        <span className="text-[10px] text-slate-400 tabular-nums">
                          {inv.data_completeness != null ? `${inv.data_completeness}% data` : "—"} · {inv.reasoning_mode}
                        </span>
                      </div>
                      <p className="text-xs font-medium text-slate-800 dark:text-slate-100 line-clamp-2">{inv.objective}</p>
                      <p className="text-[11px] text-slate-400 mt-1">
                        By {inv.initiator_agent} · Outlet {inv.outlet_id ?? "Network"}
                      </p>
                    </button>
                  ))}
                </div>

                <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 max-h-[420px] overflow-y-auto">
                  {!selectedRef ? (
                    <p className="text-xs text-slate-400">Select an investigation to inspect delegated tasks, findings, evidence provenance, and conflicts.</p>
                  ) : detailQ.isLoading ? <CardSkeleton /> : detailQ.isError ? (
                    <ErrorState message="Couldn't load investigation details." onRetry={detailQ.refetch} />
                  ) : detailQ.data && (
                    <div className="space-y-4">
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <p className="text-sm font-semibold text-slate-900 dark:text-white">{detailQ.data.objective}</p>
                          <p className="text-[11px] text-slate-500 dark:text-slate-400 mt-1">{detailQ.data.summary}</p>
                        </div>
                        <button
                          onClick={() => reportMutation.mutate(detailQ.data.investigation_id)}
                          disabled={reportMutation.isPending}
                          className="shrink-0 px-2.5 py-1.5 rounded-lg text-[11px] font-medium border border-blue-200 dark:border-blue-500/30 text-blue-600 dark:text-blue-400 hover:bg-blue-50 dark:hover:bg-blue-500/10"
                        >
                          Generate Decision Report
                        </button>
                      </div>

                      <div>
                        <p className="text-[11px] uppercase tracking-wide text-slate-400 mb-1.5">Delegation Tasks ({detailQ.data.tasks.length})</p>
                        <div className="space-y-1">
                          {detailQ.data.tasks.map((t) => (
                            <div key={t.task_id} className="flex items-center justify-between text-[11px] rounded-lg bg-slate-50 dark:bg-slate-900/60 px-2.5 py-1.5">
                              <span className="font-medium text-slate-700 dark:text-slate-200">{t.assigned_agent}</span>
                              <span className="text-slate-400">{t.status} · {t.duration_ms}ms</span>
                            </div>
                          ))}
                        </div>
                      </div>

                      {detailQ.data.conflicts.length > 0 && (
                        <div>
                          <p className="text-[11px] uppercase tracking-wide text-rose-500 mb-1.5 flex items-center gap-1">
                            <AlertTriangle size={12} /> Conflicts Detected ({detailQ.data.conflicts.length})
                          </p>
                          <div className="space-y-2">
                            {detailQ.data.conflicts.map((c) => (
                              <div key={c.conflict_id} className="rounded-lg border border-rose-200 dark:border-rose-500/30 bg-rose-50/40 dark:bg-rose-500/5 p-2.5 text-[11px]">
                                <p className="font-semibold text-rose-700 dark:text-rose-300">{c.conflict_type} ({c.agent_a} vs {c.agent_b})</p>
                                <p className="text-slate-600 dark:text-slate-300 mt-0.5">{c.description}</p>
                                <p className="text-slate-500 dark:text-slate-400 mt-1"><span className="font-medium">Resolution ({c.resolution_rule}):</span> {c.resolution_rationale}</p>
                                {c.suggested_alternative && <p className="text-blue-600 dark:text-blue-400 mt-0.5">Alternative: {c.suggested_alternative}</p>}
                              </div>
                            ))}
                          </div>
                        </div>
                      )}

                      <div>
                        <p className="text-[11px] uppercase tracking-wide text-slate-400 mb-1.5">Findings ({detailQ.data.findings.length})</p>
                        <div className="space-y-2">
                          {detailQ.data.findings.map((f) => (
                            <div key={f.finding_id} className="rounded-lg border border-slate-200 dark:border-slate-800 p-2.5 text-[11px]">
                              <div className="flex flex-wrap items-center gap-1.5 mb-1">
                                <StatusBadge label={f.severity} tone={priorityTone[f.severity] || "info"} />
                                <span className="font-medium text-slate-700 dark:text-slate-200">{f.agent_key}</span>
                                <span className="text-slate-400">· {f.analysis_method}</span>
                                {f.confidence != null && <span className="text-slate-400">· conf {f.confidence}% ({f.confidence_kind})</span>}
                              </div>
                              <p className="text-slate-600 dark:text-slate-300">{f.summary}</p>
                            </div>
                          ))}
                        </div>
                      </div>

                      <div>
                        <p className="text-[11px] uppercase tracking-wide text-slate-400 mb-1.5">Evidence Provenance ({detailQ.data.evidence.length})</p>
                        <div className="space-y-1">
                          {detailQ.data.evidence.slice(0, 12).map((ev) => (
                            <div key={ev.evidence_id} className="text-[11px] rounded-lg bg-slate-50 dark:bg-slate-900/60 px-2.5 py-1.5">
                              <span className="font-medium text-slate-700 dark:text-slate-200">{ev.source_table}.{ev.metric_name}</span>
                              <span className="text-slate-400"> · {ev.calculation_method} · by {ev.producing_agent}</span>
                            </div>
                          ))}
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        )}

        {tab === "decisions" && (
          <div className="space-y-5">
            {reportsQ.isLoading || outcomesQ.isLoading ? <CardSkeleton /> : (
              <>
                <div>
                  <p className="text-xs font-semibold text-slate-700 dark:text-slate-200 mb-2">Generated Decision Reports</p>
                  {(reportsQ.data || []).length === 0 ? (
                    <EmptyState title="No decision reports yet" subtitle="Open an investigation and click Generate Decision Report." />
                  ) : (
                    <div className="space-y-3">
                      {reportsQ.data.map((r) => (
                        <div key={r.report_id} className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 space-y-2">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">{r.business_problem}</p>
                            <span className="text-[11px] text-slate-400">Evidence quality: {r.evidence_quality_score ?? 0}/100 · {r.reasoning_mode}</span>
                          </div>
                          {r.impact_scenarios?.base && (
                            <div className="grid grid-cols-3 gap-2 text-[11px]">
                              {["low", "base", "high"].map((tier) => (
                                <div key={tier} className="rounded-lg bg-slate-50 dark:bg-slate-900/60 p-2">
                                  <p className="uppercase text-slate-400">{tier} scenario</p>
                                  <p className="font-semibold text-slate-800 dark:text-slate-100">+{r.impact_scenarios[tier]?.assumed_delta_pct}% (₹{r.impact_scenarios[tier]?.estimated_delta})</p>
                                </div>
                              ))}
                            </div>
                          )}
                          <p className="text-[11px] text-amber-600 dark:text-amber-400">{r.impact_scenarios?.disclaimer || r.uncertainty_notes}</p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div>
                  <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                    <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Recommendation Outcomes & Causal Safeguards</p>
                    {outcomesQ.data?.learning_summary && (
                      <span className="text-[11px] text-slate-400">
                        Tracked: {outcomesQ.data.learning_summary.total_tracked} · Evaluated: {outcomesQ.data.learning_summary.evaluated_count}
                      </span>
                    )}
                  </div>
                  {(outcomesQ.data?.items || []).length === 0 ? (
                    <EmptyState title="No tracked recommendation outcomes yet" subtitle="Create an outcome tracker via POST /api/v1/intelligence/outcomes to monitor 7/14/30-day changes." />
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs">
                        <thead>
                          <tr className="text-left text-[11px] uppercase text-slate-400 border-b border-slate-200 dark:border-slate-800">
                            <th className="py-2 pr-3">Rec #</th>
                            <th className="py-2 pr-3">Metric</th>
                            <th className="py-2 pr-3">Horizon</th>
                            <th className="py-2 pr-3">Baseline</th>
                            <th className="py-2 pr-3">Follow-up</th>
                            <th className="py-2 pr-3">Attribution Label</th>
                          </tr>
                        </thead>
                        <tbody>
                          {outcomesQ.data.items.map((o) => (
                            <tr key={o.id} className="border-b border-slate-100 dark:border-slate-800/60">
                              <td className="py-2 pr-3">#{o.recommendation_id}</td>
                              <td className="py-2 pr-3">{o.metric_name}</td>
                              <td className="py-2 pr-3">{o.evaluation_horizon_days}d</td>
                              <td className="py-2 pr-3 tabular-nums">{o.baseline_value ?? "—"}</td>
                              <td className="py-2 pr-3 tabular-nums">{o.followup_value ?? "—"}</td>
                              <td className="py-2 pr-3 text-[11px]">{o.attribution_label}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
        )}

        {tab === "autonomy" && (
          <div className="space-y-5">
            {autonomyQ.isLoading ? <CardSkeleton /> : autonomyQ.isError ? (
              <ErrorState message="Couldn't load autonomy status." onRetry={autonomyQ.refetch} />
            ) : autonomyQ.data && (
              <>
                <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <div>
                    <p className="text-sm font-semibold text-slate-800 dark:text-slate-100 flex items-center gap-1.5">
                      <Activity size={14} className="text-emerald-500" />
                      Global Mode: {autonomyQ.data.autonomy_mode} (default: {autonomyQ.data.default_mode})
                    </p>
                    <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                      Human approval remains authoritative for all forbidden and medium/high-risk actions: {autonomyQ.data.never_autonomous_actions.join(", ")}.
                    </p>
                  </div>
                  {isAdmin && (
                    <div className="flex items-center gap-2">
                      <input
                        value={haltReason}
                        onChange={(e) => setHaltReason(e.target.value)}
                        className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 w-48"
                        placeholder="Reason"
                      />
                      <button
                        onClick={() => haltMutation.mutate(!autonomyQ.data.emergency_halted)}
                        disabled={haltMutation.isPending}
                        className={`px-3 py-1.5 rounded-lg text-xs font-medium text-white ${
                          autonomyQ.data.emergency_halted ? "bg-emerald-600" : "bg-rose-600"
                        }`}
                      >
                        {autonomyQ.data.emergency_halted ? "Resume Switch" : "Emergency Halt"}
                      </button>
                    </div>
                  )}
                </div>

                <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 space-y-3">
                  <p className="text-xs font-semibold text-slate-700 dark:text-slate-200 flex items-center gap-1.5">
                    <FlaskConical size={13} className="text-purple-500" /> Zero-Mutation Dry-Run Action Simulator
                  </p>
                  <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                    <select
                      value={simActionType}
                      onChange={(e) => setSimActionType(e.target.value)}
                      className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                    >
                      <option value="inventory_status_update">inventory_status_update</option>
                      <option value="staff_shift_assignment">staff_shift_assignment</option>
                      <option value="purchase_order_draft">purchase_order_draft</option>
                      <option value="recommendation_status_update">recommendation_status_update</option>
                      <option value="internal_notification">internal_notification</option>
                      <option value="email_notification">email_notification</option>
                    </select>
                    <select
                      value={simOutletId}
                      onChange={(e) => setSimOutletId(e.target.value)}
                      className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                    >
                      <option value="">Outlet (optional)</option>
                      {(outletsQ.data || []).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
                    </select>
                    <button
                      onClick={() => simMutation.mutate()}
                      disabled={simMutation.isPending}
                      className="px-3 py-2 rounded-lg text-xs font-medium text-white bg-purple-600 hover:bg-purple-700"
                    >
                      {simMutation.isPending ? "Simulating..." : "Run Dry-Run Simulation"}
                    </button>
                  </div>
                  <textarea
                    rows={3}
                    value={simPayloadText}
                    onChange={(e) => setSimPayloadText(e.target.value)}
                    className="w-full font-mono text-[11px] rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 p-2.5"
                  />
                  {simResult && (
                    <div className={`rounded-lg border p-3 text-xs space-y-1 ${simResult.valid ? "border-emerald-200 dark:border-emerald-500/30" : "border-rose-200 dark:border-rose-500/30"}`}>
                      <div className="flex items-center gap-2 font-semibold">
                        {simResult.valid ? <CheckCircle2 size={14} className="text-emerald-500" /> : <ShieldAlert size={14} className="text-rose-500" />}
                        <span>{simResult.valid ? "Valid Dry-Run" : "Rejected"} · DB Mutated: {String(simResult.mutated_database)}</span>
                      </div>
                      <p>Policy decision: <span className="font-medium">{simResult.policy_evaluation?.decision}</span> · Requires approval: {String(simResult.requires_approval)}</p>
                      {simResult.expected_changes?.length > 0 && <p>Expected: {simResult.expected_changes.join("; ")}</p>}
                      {simResult.rejection_reasons?.length > 0 && <p className="text-rose-600 dark:text-rose-400">Reasons: {simResult.rejection_reasons.join("; ")}</p>}
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
        )}
      </GlassCard>
    </div>
  );
}
