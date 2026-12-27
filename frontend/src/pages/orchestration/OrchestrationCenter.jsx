import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Ban,
  Bot,
  CheckCircle2,
  GitMerge,
  Layers,
  Network,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  UserCheck,
  GitFork,
  BrainCircuit,
  ShieldAlert as ShieldRiskIcon,
  Scale,
} from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, EmptyState, ErrorState } from "../../components/common/States";
import { orchestrationService } from "../../services/orchestrationService";
import { outletService } from "../../services/outletService";
import { wsClient } from "../../services/wsClient";
import { useToast } from "../../context/ToastContext";
import HumanReviewTab from "./HumanReviewTab";
import CollaborationTab from "./CollaborationTab";
import AdaptiveLearningTab from "./AdaptiveLearningTab";
import RiskAutonomyTab from "./RiskAutonomyTab";
import PerformanceGovernanceTab from "./PerformanceGovernanceTab";

const TABS = [
  { id: "overview", label: "Overview", icon: Network },
  { id: "agents", label: "Agent Registry", icon: Bot },
  { id: "planner", label: "Execution Planner", icon: GitMerge },
  { id: "monitor", label: "Execution Monitor", icon: Layers },
  { id: "conflicts", label: "Conflict Center", icon: AlertTriangle },
  { id: "review", label: "Human Review", icon: UserCheck },
  { id: "collaboration", label: "Collaboration", icon: GitFork },
  { id: "learning", label: "Adaptive Learning", icon: BrainCircuit },
  { id: "autonomy", label: "Risk & Autonomy", icon: ShieldRiskIcon },
  { id: "governance", label: "Performance & Governance", icon: Scale },
];

const statusTone = {
  CREATED: "info",
  PLANNING: "info",
  PLANNED: "info",
  RUNNING: "warning",
  PARTIALLY_COMPLETED: "warning",
  VALIDATING: "info",
  CONFLICT_DETECTED: "danger",
  NEEDS_HUMAN_REVIEW: "danger",
  COMPLETED: "success",
  FAILED: "danger",
  CANCELLED: "warning",
  SUCCEEDED: "success",
  PENDING: "info",
  SKIPPED: "warning",
  TIMED_OUT: "danger",
  RESOLVED: "success",
  DETECTED: "danger",
  VALID: "success",
  REJECTED: "danger",
  healthy: "success",
  degraded: "warning",
  unhealthy: "danger",
  disabled: "warning",
  not_run: "info",
  available: "success",
  busy: "warning",
  unavailable: "danger",
};

const ORCH_EVENTS = [
  "orchestration.created",
  "orchestration.planned",
  "orchestration.started",
  "task.assigned",
  "agent.started",
  "agent.completed",
  "agent.failed",
  "conflict.detected",
  "orchestration.completed",
  "orchestration.cancelled",
  "orchestration.conflict.resolution_requested",
  "orchestration.conflict.resolved",
  "orchestration.reanalysis.requested",
  "orchestration.proposal.created",
  "orchestration.proposal.status_changed",
  "collaboration.created",
  "delegation.requested",
  "delegation.accepted",
  "delegation.started",
  "delegation.progress",
  "delegation.completed",
  "delegation.failed",
  "collaboration.finding_submitted",
  "collaboration.completed",
  "learning.feedback_received",
  "learning.outcome_verified",
  "learning.evaluation_completed",
  "learning.adjustment_proposed",
  "learning.adjustment_rejected",
  "learning.profile_activated",
  "learning.profile_rolled_back",
  "learning.degradation_detected",
  "autonomy.emergency_stop.activated",
  "autonomy.emergency_stop.resumed",
  "autonomy.approval_only.enabled",
  "autonomy.approval_only.disabled",
  "autonomy.policy.created",
  "autonomy.policy.updated",
  "autonomy.policy.toggled",
  "autonomy.decision_made",
  "autonomy.action_executed",
  "governance.evaluation_completed",
  "governance.request_created",
  "governance.status_changed",
];

function KpiCard({ label, value, tone = "text-slate-900 dark:text-white", subtitle }) {
  return (
    <GlassCard className="p-4">
      <p className="text-[11px] font-medium uppercase tracking-wider text-slate-500 dark:text-slate-400">
        {label}
      </p>
      <p className={`text-2xl font-bold mt-1 ${tone}`}>{value ?? 0}</p>
      {subtitle && <p className="text-[11px] text-slate-400 mt-1">{subtitle}</p>}
    </GlassCard>
  );
}

export default function OrchestrationCenter() {
  const [tab, setTab] = useState("overview");
  const [selectedRunUid, setSelectedRunUid] = useState(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [title, setTitle] = useState("Comprehensive Outlet Assessment");
  const [objective, setObjective] = useState("Run outlet performance, inventory demand, marketing ROI, and audit risk checks.");
  const [outletId, setOutletId] = useState("");
  const [executeImmediately, setExecuteImmediately] = useState(false);

  const queryClient = useQueryClient();
  const toast = useToast();

  // Reuse existing authenticated WebSocket client with polling fallback
  useEffect(() => {
    const unsubs = ORCH_EVENTS.map((ev) =>
      wsClient.subscribe(ev, () => {
        queryClient.invalidateQueries({ queryKey: ["orchestration"] });
      }),
    );
    return () => unsubs.forEach((fn) => fn());
  }, [queryClient]);

  const healthQ = useQuery({
    queryKey: ["orchestration", "health"],
    queryFn: orchestrationService.health,
    refetchInterval: 15000,
  });

  const agentsQ = useQuery({
    queryKey: ["orchestration", "agents"],
    queryFn: orchestrationService.agents,
    refetchInterval: 30000,
  });

  const runsQ = useQuery({
    queryKey: ["orchestration", "runs", statusFilter],
    queryFn: () => orchestrationService.listRuns({ page_size: 50, ...(statusFilter ? { status: statusFilter } : {}) }),
    refetchInterval: 10000,
  });

  const outletsQ = useQuery({
    queryKey: ["outlets", "list"],
    queryFn: () => outletService.list(),
  });

  const runs = runsQ.data?.items || [];
  const activeRunUid = selectedRunUid || (runs.length > 0 ? runs[0].run_uid : null);

  const runDetailQ = useQuery({
    queryKey: ["orchestration", "run", activeRunUid],
    queryFn: () => orchestrationService.getRun(activeRunUid),
    enabled: Boolean(activeRunUid),
  });

  const tasksQ = useQuery({
    queryKey: ["orchestration", "tasks", activeRunUid],
    queryFn: () => orchestrationService.getTasks(activeRunUid),
    enabled: Boolean(activeRunUid),
  });

  const resultsQ = useQuery({
    queryKey: ["orchestration", "results", activeRunUid],
    queryFn: () => orchestrationService.getResults(activeRunUid),
    enabled: Boolean(activeRunUid),
  });

  const conflictsQ = useQuery({
    queryKey: ["orchestration", "conflicts", activeRunUid],
    queryFn: () => orchestrationService.getConflicts(activeRunUid),
    enabled: Boolean(activeRunUid),
  });

  const createMutation = useMutation({
    mutationFn: () =>
      orchestrationService.createRun({
        title: title.trim(),
        objective: objective.trim(),
        outlet_id: outletId ? Number(outletId) : undefined,
        execute_immediately: executeImmediately,
      }),
    onSuccess: (created) => {
      setSelectedRunUid(created.run_uid);
      queryClient.invalidateQueries({ queryKey: ["orchestration"] });
      toast?.success?.(`Orchestration run created (${created.status}).`);
      setTab("planner");
    },
    onError: (err) => {
      toast?.error?.(err?.response?.data?.detail || "Failed to create orchestration run.");
    },
  });

  const executeMutation = useMutation({
    mutationFn: (uid) => orchestrationService.executeRun(uid),
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ["orchestration"] });
      toast?.success?.(`Run executed: ${updated.status}`);
    },
    onError: (err) => {
      toast?.error?.(err?.response?.data?.detail || "Failed to execute run.");
    },
  });

  const cancelMutation = useMutation({
    mutationFn: (uid) => orchestrationService.cancelRun(uid, "Cancelled from Orchestration Center"),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["orchestration"] });
      toast?.success?.("Orchestration run cancelled.");
    },
    onError: (err) => {
      toast?.error?.(err?.response?.data?.detail || "Failed to cancel run.");
    },
  });

  const byStatus = healthQ.data?.runs_by_status || {};
  const runningCount = (byStatus.RUNNING || 0) + (byStatus.PLANNING || 0) + (byStatus.VALIDATING || 0);
  const completedCount = byStatus.COMPLETED || 0;
  const failedCount = byStatus.FAILED || 0;
  const reviewCount = byStatus.NEEDS_HUMAN_REVIEW || 0;
  const runDetail = runDetailQ.data;
  const taskWaves = tasksQ.data?.waves || [];
  const tasks = tasksQ.data?.tasks || [];
  const results = resultsQ.data?.results || [];
  const conflicts = conflictsQ.data?.conflicts || [];
  const agents = agentsQ.data?.agents || [];

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="MODULE 7.1 · AGENTIC COORDINATION"
        title="Orchestration Center"
        subtitle="Deterministic DAG planning, bounded multi-agent execution, result validation, conflict detection, and human-review routing. Strictly read-only — zero direct business mutations."
        action={
          <button
            onClick={() => queryClient.invalidateQueries({ queryKey: ["orchestration"] })}
            className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-medium border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
          >
            <RefreshCw size={14} /> Refresh
          </button>
        }
      />

      {/* Safety Banner */}
      <div className="rounded-xl border border-blue-200/80 dark:border-blue-500/30 bg-blue-50/70 dark:bg-blue-500/10 px-4 py-2.5 flex items-center gap-2 text-xs text-blue-800 dark:text-blue-200">
        <ShieldCheck size={15} className="shrink-0" />
        <span>
          <strong>Approval Boundary Enforced:</strong> Orchestration coordinates registered read-only agents only. Proposed actions must go through Recommendations → Workflows → Approval Inbox → Action Center.
        </span>
      </div>

      {/* KPI Strip */}
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
        <KpiCard label="Total Runs" value={healthQ.data?.runs_total ?? 0} subtitle={`${healthQ.data?.registered_agents_enabled ?? 0}/${healthQ.data?.registered_agents_total ?? 0} agents enabled`} />
        <KpiCard label="Active / Running" value={runningCount} tone="text-amber-600 dark:text-amber-400" />
        <KpiCard label="Completed" value={completedCount} tone="text-emerald-600 dark:text-emerald-400" />
        <KpiCard label="Failed" value={failedCount} tone="text-rose-600 dark:text-rose-400" />
        <KpiCard label="Human Review Required" value={reviewCount} tone="text-purple-600 dark:text-purple-400" />
      </div>

      {/* Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-slate-200/70 dark:border-slate-800 pb-2">
        {TABS.map((t) => (
          <button
            key={t.id}
            onClick={() => setTab(t.id)}
            className={`flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-medium transition-all ${
              tab === t.id
                ? "bg-gradient-to-r from-blue-600 to-purple-600 text-white shadow-sm"
                : "text-slate-500 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
            }`}
          >
            <t.icon size={14} /> {t.label}
          </button>
        ))}
      </div>

      {/* OVERVIEW */}
      {tab === "overview" && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <GlassCard className="p-5 lg:col-span-2">
            <h2 className="font-semibold text-slate-900 dark:text-white mb-1 flex items-center gap-2">
              <Plus size={16} className="text-blue-500" /> Create Orchestration Run
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">
              Plans a deterministic multi-agent DAG across enabled registered agents.
            </p>
            <div className="space-y-3">
              <div>
                <label className="text-xs font-medium text-slate-500 block mb-1">Run Title</label>
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  className="w-full text-sm rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                  placeholder="Enter run title"
                />
              </div>
              <div>
                <label className="text-xs font-medium text-slate-500 block mb-1">Objective</label>
                <textarea
                  rows={3}
                  value={objective}
                  onChange={(e) => setObjective(e.target.value)}
                  className="w-full text-sm rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                  placeholder="Describe what agents should analyze..."
                />
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-end">
                <div>
                  <label className="text-xs font-medium text-slate-500 block mb-1">Outlet Scope</label>
                  <select
                    value={outletId}
                    onChange={(e) => setOutletId(e.target.value)}
                    className="w-full text-sm rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                  >
                    <option value="">All authorized outlets</option>
                    {(outletsQ.data || []).map((o) => (
                      <option key={o.id} value={o.id}>{o.name}</option>
                    ))}
                  </select>
                </div>
                <label className="flex items-center gap-2 text-xs text-slate-600 dark:text-slate-300 pb-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={executeImmediately}
                    onChange={(e) => setExecuteImmediately(e.target.checked)}
                    className="rounded border-slate-300"
                  />
                  Execute immediately after planning
                </label>
              </div>
              <button
                onClick={() => createMutation.mutate()}
                disabled={createMutation.isPending || title.trim().length < 3 || objective.trim().length < 5}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-blue-600 to-purple-600 shadow-md disabled:opacity-60"
              >
                <Network size={15} /> {createMutation.isPending ? "Planning..." : "Create Run"}
              </button>
            </div>
          </GlassCard>

          <GlassCard className="p-5">
            <h2 className="font-semibold text-slate-900 dark:text-white mb-3">Recent Runs</h2>
            {runsQ.isLoading ? (
              <CardSkeleton />
            ) : runsQ.isError ? (
              <ErrorState message="Could not load orchestration runs." onRetry={runsQ.refetch} />
            ) : runs.length === 0 ? (
              <EmptyState title="No orchestration runs yet" description="Create a run to generate a deterministic multi-agent plan." />
            ) : (
              <div className="space-y-2 max-h-80 overflow-y-auto">
                {runs.slice(0, 8).map((r) => (
                  <button
                    key={r.run_uid}
                    onClick={() => { setSelectedRunUid(r.run_uid); setTab("monitor"); }}
                    className={`w-full text-left rounded-xl border p-3 transition ${
                      activeRunUid === r.run_uid
                        ? "border-blue-400 bg-blue-50/50 dark:bg-blue-500/10"
                        : "border-slate-100 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/40"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-xs font-semibold text-slate-800 dark:text-slate-100 truncate">{r.title}</p>
                      <StatusBadge label={r.status} tone={statusTone[r.status] || "info"} />
                    </div>
                    <p className="text-[11px] text-slate-400 mt-1">
                      {r.outlet_id ? `Outlet #${r.outlet_id}` : "Network scope"} · {r.created_at ? new Date(r.created_at).toLocaleString("en-IN") : ""}
                    </p>
                  </button>
                ))}
              </div>
            )}
          </GlassCard>
        </div>
      )}

      {/* AGENT REGISTRY */}
      {tab === "agents" && (
        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Registered Orchestration Agents</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">
            Reuses existing <code>agent_registry</code> records. No duplicate registry tables.
          </p>
          {agentsQ.isLoading ? (
            <CardSkeleton />
          ) : agentsQ.isError ? (
            <ErrorState message="Could not load registered agents." onRetry={agentsQ.refetch} />
          ) : agents.length === 0 ? (
            <EmptyState title="No registered agents found" />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              {agents.map((a) => (
                <div key={a.key} className="rounded-xl border border-slate-200/80 dark:border-slate-800 p-4 space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="text-sm font-semibold text-slate-900 dark:text-white">{a.name}</p>
                      <p className="text-[11px] text-slate-400 font-mono">{a.key} · v{a.version} · {a.analysis_method}</p>
                    </div>
                    <div className="flex gap-1.5 flex-wrap justify-end">
                      <StatusBadge label={a.health} tone={statusTone[a.health] || "info"} />
                      <StatusBadge label={a.availability} tone={statusTone[a.availability] || "info"} />
                    </div>
                  </div>
                  <p className="text-xs text-slate-600 dark:text-slate-300">{a.responsibility}</p>
                  <div className="flex flex-wrap gap-1">
                    {(a.capabilities || []).map((c) => (
                      <span key={c} className="px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 text-[10px] font-medium text-slate-600 dark:text-slate-300">
                        {c}
                      </span>
                    ))}
                  </div>
                  <p className="text-[11px] text-slate-400">
                    Limits: timeout {a.execution_limits?.timeout_seconds}s · max retries {a.execution_limits?.max_retries} · max concurrent {a.execution_limits?.max_concurrent_tasks} · read-only
                  </p>
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      )}

      {/* EXECUTION PLANNER */}
      {tab === "planner" && (
        <GlassCard className="p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="font-semibold text-slate-900 dark:text-white">DAG Execution Planner</h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                {runDetail ? `${runDetail.title} (${runDetail.run_uid.slice(0, 10)})` : "Select or create a run to inspect its dependency waves."}
              </p>
            </div>
            {runDetail && (
              <div className="flex items-center gap-2">
                <StatusBadge label={runDetail.status} tone={statusTone[runDetail.status] || "info"} />
                {runDetail.status === "PLANNED" && (
                  <button
                    onClick={() => executeMutation.mutate(runDetail.run_uid)}
                    disabled={executeMutation.isPending}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-white bg-emerald-600 hover:bg-emerald-700 disabled:opacity-60"
                  >
                    <Play size={13} /> Execute Plan
                  </button>
                )}
                {!["COMPLETED", "FAILED", "CANCELLED"].includes(runDetail.status) && (
                  <button
                    onClick={() => cancelMutation.mutate(runDetail.run_uid)}
                    disabled={cancelMutation.isPending}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium text-rose-600 border border-rose-200 dark:border-rose-500/40 hover:bg-rose-50 dark:hover:bg-rose-500/10"
                  >
                    <Ban size={13} /> Cancel
                  </button>
                )}
              </div>
            )}
          </div>

          {!activeRunUid ? (
            <EmptyState title="No run selected" description="Create a run in Overview to view its planned DAG." />
          ) : tasksQ.isLoading ? (
            <CardSkeleton />
          ) : tasksQ.isError ? (
            <ErrorState message="Could not load task plan." onRetry={tasksQ.refetch} />
          ) : (
            <div className="space-y-4">
              {taskWaves.map((wave, waveIdx) => (
                <div key={waveIdx} className="rounded-xl border border-slate-200/80 dark:border-slate-800 p-4">
                  <p className="text-xs font-semibold text-blue-600 dark:text-blue-400 mb-3">
                    Wave {waveIdx} {wave.length > 1 ? `(${wave.length} parallelizable tasks)` : "(sequential stage)"}
                  </p>
                  <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                    {tasks.filter((t) => t.execution_order === waveIdx).map((t) => (
                      <div key={t.task_uid} className="rounded-lg bg-slate-50 dark:bg-slate-900/60 border border-slate-200/70 dark:border-slate-800 p-3">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-slate-800 dark:text-slate-100">{t.title}</span>
                          <StatusBadge label={t.status} tone={statusTone[t.status] || "info"} />
                        </div>
                        <p className="text-[11px] font-mono text-slate-500 mt-1">{t.task_key} → {t.assigned_agent_key}</p>
                        <p className="text-[11px] text-slate-400 mt-1">Priority {t.priority} · Attempts {t.attempt_count}/{t.max_retries + 1}</p>
                        {t.dependencies?.length > 0 && (
                          <p className="text-[11px] text-purple-600 dark:text-purple-400 mt-1">
                            Depends on: {t.dependencies.map((d) => d.depends_on_task_key).join(", ")}
                          </p>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      )}

      {/* EXECUTION MONITOR & DETAIL */}
      {tab === "monitor" && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <GlassCard className="p-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="font-semibold text-slate-900 dark:text-white">Runs</h2>
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
                className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1"
              >
                <option value="">All statuses</option>
                {["PLANNED", "RUNNING", "PARTIALLY_COMPLETED", "NEEDS_HUMAN_REVIEW", "COMPLETED", "FAILED", "CANCELLED"].map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
            </div>
            {runsQ.isLoading ? <CardSkeleton /> : runs.length === 0 ? (
              <EmptyState title="No runs match filter" />
            ) : (
              <div className="space-y-2 max-h-[520px] overflow-y-auto">
                {runs.map((r) => (
                  <button
                    key={r.run_uid}
                    onClick={() => setSelectedRunUid(r.run_uid)}
                    className={`w-full text-left rounded-xl border p-3 ${
                      activeRunUid === r.run_uid
                        ? "border-blue-500 bg-blue-50/50 dark:bg-blue-500/10"
                        : "border-slate-100 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/40"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-xs font-semibold truncate">{r.title}</span>
                      <StatusBadge label={r.status} tone={statusTone[r.status] || "info"} />
                    </div>
                    <p className="text-[11px] text-slate-400 mt-1 font-mono">{r.run_uid.slice(0, 12)}</p>
                  </button>
                ))}
              </div>
            )}
          </GlassCard>

          <GlassCard className="p-5 lg:col-span-2 space-y-4">
            {!runDetail ? (
              <EmptyState title="Select a run to inspect execution detail" />
            ) : (
              <>
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="font-semibold text-slate-900 dark:text-white">{runDetail.title}</h2>
                    <p className="text-xs text-slate-500 mt-0.5">{runDetail.objective}</p>
                    <p className="text-[11px] font-mono text-slate-400 mt-1">
                      UID: {runDetail.run_uid} · Correlation: {runDetail.correlation_id}
                    </p>
                  </div>
                  <div className="flex items-center gap-2">
                    <StatusBadge label={runDetail.status} tone={statusTone[runDetail.status] || "info"} />
                    {runDetail.status === "PLANNED" && (
                      <button
                        onClick={() => executeMutation.mutate(runDetail.run_uid)}
                        className="px-3 py-1.5 rounded-lg text-xs font-medium text-white bg-emerald-600 hover:bg-emerald-700"
                      >
                        Execute
                      </button>
                    )}
                  </div>
                </div>

                {runDetail.approval_required && (
                  <div className="rounded-lg border border-amber-300 dark:border-amber-500/40 bg-amber-50 dark:bg-amber-500/10 p-3 text-xs text-amber-800 dark:text-amber-200 flex items-center gap-2">
                    <ShieldAlert size={15} />
                    <span>
                      <strong>Approval / Human Review Required:</strong> No operational mutations were executed automatically.
                    </span>
                  </div>
                )}

                {/* Results */}
                <div>
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">
                    Validated Agent Results ({results.length})
                  </h3>
                  {results.length === 0 ? (
                    <p className="text-xs text-slate-400">No execution results recorded yet.</p>
                  ) : (
                    <div className="space-y-2">
                      {results.map((res) => (
                        <div key={res.result_uid} className="rounded-lg border border-slate-200/80 dark:border-slate-800 p-3">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="text-xs font-semibold text-slate-800 dark:text-slate-100">
                              {res.agent_key} · <span className="uppercase text-[10px] text-blue-600">{res.result_kind}</span>
                            </span>
                            <div className="flex gap-1.5">
                              <StatusBadge label={res.validation_status} tone={statusTone[res.validation_status] || "info"} />
                              <StatusBadge label={res.signal_direction} tone={res.severity === "critical" || res.severity === "high" ? "danger" : "info"} />
                            </div>
                          </div>
                          <p className="text-xs text-slate-600 dark:text-slate-300 mt-1">{res.summary}</p>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* State Transition Timeline */}
                <div>
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">
                    Execution Timeline & Audit Trail
                  </h3>
                  <div className="space-y-1.5">
                    {(runDetail.transitions || []).map((tr) => (
                      <div key={tr.id} className="flex items-start gap-2 text-xs">
                        <CheckCircle2 size={13} className="text-blue-500 mt-0.5 shrink-0" />
                        <div>
                          <span className="font-mono font-medium">{tr.from_state || "INIT"} → {tr.to_state}</span>
                          <span className="text-slate-400 ml-2">{tr.transitioned_at ? new Date(tr.transitioned_at).toLocaleString("en-IN") : ""}</span>
                          {tr.reason && <p className="text-[11px] text-slate-500">{tr.reason}</p>}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </>
            )}
          </GlassCard>
        </div>
      )}

      {/* CONFLICT CENTER */}
      {tab === "conflicts" && (
        <GlassCard className="p-5 space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <h2 className="font-semibold text-slate-900 dark:text-white">Conflict Center</h2>
              <p className="text-xs text-slate-500 dark:text-slate-400">
                Incompatible agent findings for {runDetail ? runDetail.title : "selected run"}. Original agent results are always preserved.
              </p>
            </div>
            {conflictsQ.data?.requires_human_review && (
              <StatusBadge label="NEEDS_HUMAN_REVIEW" tone="danger" />
            )}
          </div>
          {conflictsQ.isLoading ? (
            <CardSkeleton />
          ) : conflicts.length === 0 ? (
            <EmptyState title="No conflicts detected for this run" description="Select a run in Overview or Execution Monitor to inspect cross-agent disagreements." />
          ) : (
            <div className="space-y-3">
              {conflicts.map((c) => (
                <div key={c.conflict_uid} className="rounded-xl border border-rose-200 dark:border-rose-500/30 bg-rose-50/40 dark:bg-rose-500/5 p-4 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-sm font-semibold text-slate-900 dark:text-white">{c.title}</span>
                    <StatusBadge label={c.status} tone={statusTone[c.status] || "danger"} />
                  </div>
                  <p className="text-xs text-slate-700 dark:text-slate-300">{c.description}</p>
                  <p className="text-[11px] text-slate-500">
                    Involved agents: <span className="font-mono">{(c.involved_agents || []).join(", ")}</span> · Strategy: <span className="font-mono">{c.resolution_strategy}</span>
                  </p>
                  <div className="rounded-lg bg-white/80 dark:bg-slate-900/60 border border-slate-200/70 dark:border-slate-800 p-2.5 text-xs text-slate-600 dark:text-slate-300">
                    {c.resolution_explanation}
                  </div>
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      )}

      {/* HUMAN REVIEW CENTER (Phase 7.2) */}
      {tab === "review" && (
        <HumanReviewTab
          runDetail={runDetail}
          results={results}
          conflicts={conflicts}
          onSelectRun={(uid) => setSelectedRunUid(uid)}
        />
      )}

      {/* COLLABORATION CENTER (Phase 7.3) */}
      {tab === "collaboration" && (
        <CollaborationTab runDetail={runDetail} />
      )}

      {/* ADAPTIVE LEARNING (Phase 7.4) */}
      {tab === "learning" && (
        <AdaptiveLearningTab />
      )}

      {/* RISK & AUTONOMY (Phase 7.5) */}
      {tab === "autonomy" && (
        <RiskAutonomyTab />
      )}

      {/* PERFORMANCE & GOVERNANCE (Phase 7.6) */}
      {tab === "governance" && (
        <PerformanceGovernanceTab />
      )}
    </div>
  );
}
