import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bot, Play, RotateCcw, Power, Activity, GitBranch, CheckCircle2, XCircle,
  Radio, History, Plug, AlertTriangle, RefreshCw, Clock3,
} from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { KPICard } from "../../components/common/KPICard";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, ErrorState, EmptyState } from "../../components/common/States";

import { agentService } from "../../services/agentService";
import { useAuth } from "../../context/AuthContext";
import { useLiveEvents } from "../../context/LiveEventsContext";
import { useToast } from "../../context/ToastContext";
import { priorityTone } from "../../utils/formatters";

const AGENT_STATUS_TONE = {
  running: "info",
  idle: "info",
  failed: "danger",
  disabled: "warning",
};

const AGENT_HEALTH_TONE = {
  healthy: "success",
  degraded: "warning",
  unhealthy: "danger",
  disabled: "warning",
  not_run: "info",
};

const WORKFLOW_STATUS_TONE = {
  pending_approval: "warning",
  approved: "info",
  in_progress: "info",
  resolved: "success",
  rejected: "danger",
  escalated: "danger",
};

const METHOD_LABEL = {
  statistical_analysis: "Statistical Analysis",
  deterministic_rules: "Deterministic Rules",
  composite_scoring: "Composite Scoring",
};

const TABS = [
  { key: "agents", label: "Agents", icon: Bot },
  { key: "live", label: "Live Stream & Messages", icon: Radio },
  { key: "workflows", label: "Correlations & Workflows", icon: GitBranch },
  { key: "history", label: "Execution History", icon: History },
  { key: "integrations", label: "Integrations", icon: Plug },
];

export default function AgentControlCenter() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const canExecute = ["admin", "regional_manager"].includes(user?.role);
  const queryClient = useQueryClient();
  const toast = useToast();
  const { status: wsStatus, lastUpdated, activeConnections, events: liveEvents } = useLiveEvents();

  const [tab, setTab] = useState("agents");
  const [expandedExec, setExpandedExec] = useState(null);
  const [wfNotes, setWfNotes] = useState({});

  const agentsQ = useQuery({ queryKey: ["agents", "registry"], queryFn: agentService.list });
  const execsQ = useQuery({ queryKey: ["agents", "executions"], queryFn: () => agentService.executions({ limit: 50 }) });
  const eventsQ = useQuery({ queryKey: ["agents", "events"], queryFn: () => agentService.events({ limit: 50 }) });
  const msgsQ = useQuery({ queryKey: ["agents", "messages"], queryFn: () => agentService.messages({ limit: 50 }) });
  const corrsQ = useQuery({ queryKey: ["agents", "correlations"], queryFn: () => agentService.correlations() });
  const wfsQ = useQuery({ queryKey: ["agents", "workflows"], queryFn: () => agentService.workflows() });
  const intQ = useQuery({ queryKey: ["agents", "integrations"], queryFn: agentService.integrations });

  const runMutation = useMutation({
    mutationFn: (key) => agentService.run(key),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["agents"] });
      toast.success(`${data.agent_key} completed: ${data.summary || data.status}`);
    },
  });

  const retryMutation = useMutation({
    mutationFn: (key) => agentService.retry(key),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["agents"] });
      toast.success("Retry executed.");
    },
  });

  const toggleMutation = useMutation({
    mutationFn: ({ key, enabled }) => agentService.toggle(key, enabled),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agents", "registry"] }),
  });

  const runAllMutation = useMutation({
    mutationFn: () => agentService.runAll(),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["agents"] });
      toast.success(`Full multi-agent cycle finished (${data.executions.length} runs).`);
    },
  });

  const decideWfMutation = useMutation({
    mutationFn: ({ id, decision, notes }) => agentService.decideWorkflow(id, decision, notes),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["agents", "workflows"] });
      toast.success("Workflow updated.");
    },
  });

  const corrStatusMutation = useMutation({
    mutationFn: ({ id, status }) => agentService.updateCorrelationStatus(id, status),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agents", "correlations"] }),
  });

  const agents = agentsQ.data || [];
  const enabledCount = agents.filter((a) => a.is_enabled).length;
  const totalRuns = agents.reduce((s, a) => s + a.total_runs, 0);
  const failedRuns = agents.reduce((s, a) => s + a.failed_runs, 0);
  const pendingWfs = (wfsQ.data || []).filter((w) => w.status === "pending_approval" || w.status === "escalated").length;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="MULTI-AGENT CONTROL · REAL-TIME"
        title="Agent Control Center"
        subtitle="Manage autonomous monitoring agents, inspect cross-agent messages, approve sensitive action workflows, and watch live WebSocket events."
        actions={
          <>
            <span className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-medium border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60">
              <span className={`w-2 h-2 rounded-full ${wsStatus === "connected" ? "bg-emerald-500 animate-pulse" : wsStatus === "connecting" ? "bg-amber-500" : "bg-slate-400"}`} />
              WS: <span className="capitalize">{wsStatus}</span>
              {activeConnections > 0 && <span className="text-slate-400">({activeConnections} client{activeConnections === 1 ? "" : "s"})</span>}
            </span>
            {isAdmin && (
              <button
                onClick={() => runAllMutation.mutate()}
                disabled={runAllMutation.isPending}
                className="flex items-center gap-1.5 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-blue-600 to-purple-600 shadow-md shadow-blue-500/25 disabled:opacity-60"
              >
                <Play size={14} /> {runAllMutation.isPending ? "Running cycle..." : "Run Full Cycle"}
              </button>
            )}
            <button
              onClick={() => queryClient.invalidateQueries({ queryKey: ["agents"] })}
              aria-label="Refresh agent control center"
              className="p-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
            >
              <RefreshCw size={15} />
            </button>
          </>
        }
      />

      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <KPICard label="Enabled Agents" value={`${enabledCount}/${agents.length}`} icon={Bot} color="#3b82f6" trend="registered" />
        <KPICard label="Total Executions" value={totalRuns} icon={Activity} color="#10b981" trend={lastUpdated ? `last ${lastUpdated.toLocaleTimeString("en-IN")}` : "live"} />
        <KPICard label="Failed Executions" value={failedRuns} icon={AlertTriangle} color="#f43f5e" trend="with retries" up={failedRuns === 0} />
        <KPICard label="Pending Approvals" value={pendingWfs} icon={Clock3} color="#f59e0b" trend="gated workflows" up={pendingWfs === 0} />
      </div>

      <div className="flex flex-wrap bg-slate-100 dark:bg-slate-800/60 rounded-lg p-1 w-fit gap-0.5">
        {TABS.map((t) => (
          <button
            key={t.key}
            onClick={() => setTab(t.key)}
            className={`flex items-center gap-1.5 px-3.5 py-2 rounded-md text-xs font-medium transition-all ${
              tab === t.key ? "bg-white dark:bg-slate-700 text-blue-600 dark:text-blue-400 shadow-sm" : "text-slate-500 dark:text-slate-400"
            }`}
          >
            <t.icon size={13} /> {t.label}
          </button>
        ))}
      </div>

      {tab === "agents" && (
        agentsQ.isLoading ? <CardSkeleton /> : agentsQ.isError ? (
          <ErrorState message="Couldn't load registered agents." onRetry={agentsQ.refetch} />
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {agents.map((a) => (
              <GlassCard key={a.key} className="p-5 flex flex-col gap-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="font-semibold text-slate-900 dark:text-white">{a.name}</h3>
                      <StatusBadge label={`status: ${a.status}`} tone={AGENT_STATUS_TONE[a.status] || "info"} />
                      <StatusBadge label={`health: ${(a.health || "not_run").replace("_", " ")}`} tone={AGENT_HEALTH_TONE[a.health] || "info"} />
                    </div>
                    <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{a.responsibility}</p>
                    {a.current_task && (
                      <p className="text-[11px] text-blue-600 dark:text-blue-400 mt-1 font-mono">Running: {a.current_task}</p>
                    )}
                    {(a.capabilities || []).length > 0 && (
                      <div className="flex flex-wrap gap-1 mt-2">
                        {a.capabilities.map((cap) => (
                          <span key={cap} className="text-[10px] px-1.5 py-0.5 rounded bg-blue-50 dark:bg-blue-500/10 text-blue-700 dark:text-blue-300 font-mono">
                            {cap}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>
                  <span className="text-[10px] font-medium px-2 py-1 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 shrink-0">
                    {METHOD_LABEL[a.analysis_method] || a.analysis_method}
                  </span>
                </div>

                <div className="grid grid-cols-3 sm:grid-cols-5 gap-2 text-center rounded-xl bg-slate-50 dark:bg-slate-900/60 p-2.5 text-xs">
                  <div><p className="text-[10px] text-slate-400">Runs</p><p className="font-semibold">{a.total_runs}</p></div>
                  <div><p className="text-[10px] text-slate-400">OK</p><p className="font-semibold text-emerald-600 dark:text-emerald-400">{a.successful_runs}</p></div>
                  <div><p className="text-[10px] text-slate-400">Fail</p><p className="font-semibold text-rose-600 dark:text-rose-400">{a.failed_runs}</p></div>
                  <div><p className="text-[10px] text-slate-400">Alerts</p><p className="font-semibold">{a.alerts_generated}</p></div>
                  <div><p className="text-[10px] text-slate-400">Avg ms</p><p className="font-semibold">{a.avg_duration_ms}</p></div>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-400">
                  <span>Last run: {a.last_run_at ? new Date(a.last_run_at).toLocaleString("en-IN") : "Never"}</span>
                  <span>Every {a.schedule_minutes}m · timeout {a.timeout_seconds ?? 30}s · retries {a.max_retries ?? 2}</span>
                </div>

                {a.last_error && (
                  <p className="text-[11px] text-rose-600 dark:text-rose-400 bg-rose-50 dark:bg-rose-500/10 rounded-lg px-2.5 py-1.5">
                    Last error: {a.last_error}
                  </p>
                )}

                <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
                  {canExecute && a.is_enabled && (
                    <button
                      onClick={() => runMutation.mutate(a.key)}
                      disabled={runMutation.isPending}
                      className="flex items-center gap-1 text-xs font-medium px-3 py-1.5 rounded-lg text-white bg-gradient-to-r from-blue-600 to-purple-600 disabled:opacity-50"
                    >
                      <Play size={12} /> Run Now
                    </button>
                  )}
                  {canExecute && a.status === "failed" && (
                    <button
                      onClick={() => retryMutation.mutate(a.key)}
                      className="flex items-center gap-1 text-xs font-medium px-3 py-1.5 rounded-lg border border-amber-300 dark:border-amber-500/40 text-amber-700 dark:text-amber-300"
                    >
                      <RotateCcw size={12} /> Retry
                    </button>
                  )}
                  {isAdmin && (
                    <button
                      onClick={() => toggleMutation.mutate({ key: a.key, enabled: !a.is_enabled })}
                      className="ml-auto flex items-center gap-1 text-xs font-medium px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
                    >
                      <Power size={12} /> {a.is_enabled ? "Disable" : "Enable"}
                    </button>
                  )}
                </div>
              </GlassCard>
            ))}
          </div>
        )
      )}

      {tab === "live" && (
        <div className="space-y-5">
        <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
          <GlassCard className="p-5">
            <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Live WebSocket Event Feed</h2>
            <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Real events pushed by the backend over WebSocket (not polling or simulated timers)</p>
            {liveEvents.length === 0 ? (
              <EmptyState title="Waiting for live events" subtitle="Run an agent or update sales/inventory/attendance to see live events appear instantly." />
            ) : (
              <div className="space-y-2 max-h-[420px] overflow-y-auto pr-1">
                {liveEvents.map((e, i) => (
                  <div key={e.event_id || i} className="rounded-lg border border-slate-200 dark:border-slate-800 p-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-blue-600 dark:text-blue-400">{e.event_type}</span>
                      <span className="text-[10px] text-slate-400">{e.timestamp ? new Date(e.timestamp).toLocaleTimeString("en-IN") : ""}</span>
                    </div>
                    <p className="text-[11px] text-slate-500 dark:text-slate-400 mt-1">
                      source: {e.source} {e.outlet_id ? `· outlet #${e.outlet_id}` : "· network"}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </GlassCard>

          <GlassCard className="p-5">
            <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Agent-to-Agent Message Bus</h2>
            <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Standardized messages exchanged between agents and the orchestrator</p>
            {msgsQ.isLoading ? <CardSkeleton /> : (msgsQ.data || []).length === 0 ? (
              <EmptyState title="No messages exchanged yet" subtitle="Run a multi-agent cycle to generate agent-to-agent messages." />
            ) : (
              <div className="space-y-2 max-h-[420px] overflow-y-auto pr-1">
                {msgsQ.data.map((m) => (
                  <div key={m.id} className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 text-xs space-y-1">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-medium text-slate-800 dark:text-slate-100">
                        {m.source_agent} → {m.target_agent}
                      </span>
                      <StatusBadge label={m.severity} tone={priorityTone[m.severity] || "info"} />
                    </div>
                    <p className="font-mono text-[11px] text-blue-600 dark:text-blue-400">{m.event_type}</p>
                    {m.recommended_next_step && <p className="text-slate-500 dark:text-slate-400">{m.recommended_next_step}</p>}
                    <p className="text-[10px] text-slate-400">
                      method: {m.analysis_method} · corr: {m.correlation_id?.slice(0, 8)} {m.outlet_id ? `· outlet #${m.outlet_id}` : ""}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </GlassCard>
        </div>

        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Persisted Event Log</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Recent validated business and system events stored in the database</p>
          {eventsQ.isLoading ? <CardSkeleton /> : (eventsQ.data || []).length === 0 ? (
            <EmptyState title="No events persisted yet" />
          ) : (
            <div className="space-y-2 max-h-[300px] overflow-y-auto pr-1">
              {eventsQ.data.map((ev) => (
                <div key={ev.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 dark:border-slate-800 px-3 py-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge label={ev.status} tone={ev.status === "processed" ? "success" : ev.status === "failed" ? "danger" : "info"} />
                    <span className="font-mono font-semibold text-blue-600 dark:text-blue-400">{ev.event_type}</span>
                    <span className="text-slate-400">source: {ev.source}</span>
                    {ev.outlet_id && <span className="text-slate-400">· outlet #{ev.outlet_id}</span>}
                  </div>
                  <span className="text-[11px] text-slate-400">{ev.created_at ? new Date(ev.created_at).toLocaleString("en-IN") : ""}</span>
                </div>
              ))}
            </div>
          )}
        </GlassCard>
        </div>
      )}

      {tab === "workflows" && (
        <div className="space-y-5">
          <GlassCard className="p-5">
            <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Cross-Agent Signal Correlations</h2>
            <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Co-occurring signals from 2+ agents on the same outlet (correlation does not prove causation)</p>
            {corrsQ.isLoading ? <CardSkeleton /> : (corrsQ.data || []).length === 0 ? (
              <EmptyState title="No active cross-agent correlations" />
            ) : (
              <div className="space-y-2.5">
                {corrsQ.data.map((c) => (
                  <div key={c.id} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3.5">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="flex flex-wrap items-center gap-2 mb-1">
                          <StatusBadge label={c.severity} tone={priorityTone[c.severity] || "info"} />
                          <span className="text-[11px] capitalize text-slate-400">{c.status}</span>
                        </div>
                        <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{c.title}</p>
                        <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{c.explanation}</p>
                        <p className="text-xs text-blue-600 dark:text-blue-400 mt-1">Action: {c.recommended_action}</p>
                      </div>
                      {c.status === "open" && (
                        <button
                          onClick={() => corrStatusMutation.mutate({ id: c.id, status: "resolved" })}
                          className="text-xs font-medium px-2.5 py-1.5 rounded-lg border border-emerald-200 dark:border-emerald-500/30 text-emerald-600"
                        >
                          Resolve
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </GlassCard>

          <GlassCard className="p-5">
            <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Action Workflows &amp; Approval Queue</h2>
            <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Sensitive actions (PO drafts, budget shifts, shift reviews, compliance closures) require authorized approval</p>
            {wfsQ.isLoading ? <CardSkeleton /> : (wfsQ.data || []).length === 0 ? (
              <EmptyState title="No action workflows yet" />
            ) : (
              <div className="space-y-3">
                {wfsQ.data.map((w) => (
                  <div key={w.id} className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 space-y-2">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <div className="flex flex-wrap items-center gap-2 mb-1">
                          <StatusBadge label={w.status.replace(/_/g, " ")} tone={WORKFLOW_STATUS_TONE[w.status] || "info"} />
                          <StatusBadge label={w.priority} tone={priorityTone[w.priority] || "info"} />
                          <span className="text-[11px] font-mono text-slate-400">{w.action_type}</span>
                          <span className="text-[11px] text-slate-400">· role: {w.assigned_role}</span>
                        </div>
                        <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{w.title}</p>
                        {w.description && <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">{w.description}</p>}
                        <p className="text-[11px] text-slate-400 mt-1">
                          Source: {w.source_agent} {w.due_date ? `· Due: ${w.due_date}` : ""}
                          {w.decision_notes ? ` · Notes: ${w.decision_notes}` : ""}
                        </p>
                      </div>
                    </div>

                    {["pending_approval", "escalated", "approved", "in_progress"].includes(w.status) && (
                      <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
                        <input
                          placeholder="Decision notes (optional)"
                          value={wfNotes[w.id] || ""}
                          onChange={(e) => setWfNotes((prev) => ({ ...prev, [w.id]: e.target.value }))}
                          className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5 flex-1 min-w-[180px]"
                        />
                        {(w.status === "pending_approval" || w.status === "escalated") && (
                          <>
                            <button
                              onClick={() => decideWfMutation.mutate({ id: w.id, decision: "approved", notes: wfNotes[w.id] })}
                              className="flex items-center gap-1 text-xs font-medium px-3 py-1.5 rounded-lg text-white bg-emerald-600 hover:bg-emerald-700"
                            >
                              <CheckCircle2 size={12} /> Approve
                            </button>
                            <button
                              onClick={() => decideWfMutation.mutate({ id: w.id, decision: "rejected", notes: wfNotes[w.id] })}
                              className="flex items-center gap-1 text-xs font-medium px-3 py-1.5 rounded-lg border border-rose-200 dark:border-rose-500/30 text-rose-600"
                            >
                              <XCircle size={12} /> Reject
                            </button>
                          </>
                        )}
                        <button
                          onClick={() => decideWfMutation.mutate({ id: w.id, decision: "resolved", notes: wfNotes[w.id] })}
                          className="text-xs font-medium px-3 py-1.5 rounded-lg border border-blue-200 dark:border-blue-500/30 text-blue-600 dark:text-blue-400"
                        >
                          Mark Resolved
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </GlassCard>
        </div>
      )}

      {tab === "history" && (
        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Agent Execution History</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Recent 50 executions with timing, trigger type, and step logs</p>
          {execsQ.isLoading ? <CardSkeleton /> : (execsQ.data || []).length === 0 ? (
            <EmptyState title="No executions logged yet" />
          ) : (
            <div className="space-y-2">
              {execsQ.data.map((ex) => (
                <div key={ex.id} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 text-xs">
                  <button
                    onClick={() => setExpandedExec((curr) => (curr === ex.id ? null : ex.id))}
                    className="w-full flex flex-wrap items-center justify-between gap-2 text-left"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusBadge label={ex.status} tone={ex.status === "succeeded" ? "success" : ex.status === "failed" ? "danger" : "info"} />
                      <span className="font-semibold text-slate-800 dark:text-slate-100">{ex.agent_key}</span>
                      <span className="text-slate-400 capitalize">{ex.trigger_type}</span>
                      <span className="text-slate-400">· {ex.duration_ms}ms</span>
                    </div>
                    <span className="text-[11px] text-slate-400">{ex.started_at ? new Date(ex.started_at).toLocaleString("en-IN") : ""}</span>
                  </button>
                  {ex.summary && <p className="text-slate-600 dark:text-slate-300 mt-1.5">{ex.summary}</p>}
                  {ex.error_message && <p className="text-rose-500 mt-1">{ex.error_message}</p>}
                  {expandedExec === ex.id && ex.logs?.length > 0 && (
                    <pre className="mt-2 p-2.5 rounded-lg bg-slate-950 text-slate-200 text-[11px] overflow-x-auto">
                      {ex.logs.join("\n")}
                    </pre>
                  )}
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      )}

      {tab === "integrations" && (
        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-1">External Integration Connectors</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Connectors without credentials are honestly marked as not connected — no external data is fabricated</p>
          {intQ.isLoading ? <CardSkeleton /> : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {(intQ.data || []).map((s) => (
                <div key={s.key} className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 flex items-start justify-between gap-3">
                  <div>
                    <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{s.name}</p>
                    <p className="text-[11px] uppercase tracking-wide text-slate-400 mt-0.5">{s.category}</p>
                    <p className="text-xs text-slate-500 dark:text-slate-400 mt-1.5">{s.config_hint}</p>
                  </div>
                  <StatusBadge label={s.status.replace("_", " ")} tone={s.status === "connected" ? "success" : s.status === "error" ? "danger" : "warning"} />
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      )}
    </div>
  );
}
