import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertOctagon,
  CheckCircle2,
  Cpu,
  History,
  RefreshCw,
  RotateCcw,
  ScrollText,
  ShieldCheck,
} from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, EmptyState, ErrorState } from "../../components/common/States";
import { operationsService } from "../../services/operationsService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";

const TABS = [
  { id: "overview", label: "Platform Overview", icon: Activity },
  { id: "agents", label: "Agent Monitoring", icon: Cpu },
  { id: "executions", label: "Execution History", icon: History },
  { id: "incidents", label: "Incident Center", icon: AlertOctagon },
  { id: "recovery", label: "Recovery & Breakers", icon: RotateCcw },
  { id: "events", label: "Telemetry Events", icon: ScrollText },
];

const healthTone = {
  healthy: "success",
  degraded: "warning",
  unavailable: "danger",
  unknown: "info",
};

const sevTone = {
  critical: "danger",
  high: "warning",
  medium: "info",
  low: "success",
  error: "danger",
  warning: "warning",
  info: "info",
};

export default function OperationsCenter() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const queryClient = useQueryClient();
  const toast = useToast();

  const [tab, setTab] = useState("overview");
  const [windowHours, setWindowHours] = useState(24);
  const [corrFilter, setCorrFilter] = useState("");

  const overviewQ = useQuery({
    queryKey: ["operations", "overview", windowHours],
    queryFn: () => operationsService.overview(windowHours),
    refetchInterval: 30000,
  });
  const agentsQ = useQuery({
    queryKey: ["operations", "agents", windowHours],
    queryFn: () => operationsService.agents({ window_hours: windowHours }),
    enabled: tab === "agents",
    refetchInterval: 30000,
  });
  const executionsQ = useQuery({
    queryKey: ["operations", "executions", windowHours],
    queryFn: () => operationsService.executions({ window_hours: windowHours, limit: 50 }),
    enabled: tab === "executions",
    refetchInterval: 30000,
  });
  const incidentsQ = useQuery({
    queryKey: ["operations", "incidents"],
    queryFn: () => operationsService.incidents({ limit: 50 }),
    enabled: tab === "incidents",
  });
  const recoveryQ = useQuery({
    queryKey: ["operations", "recovery"],
    queryFn: () => operationsService.recovery(50),
    enabled: tab === "recovery",
  });
  const eventsQ = useQuery({
    queryKey: ["operations", "events", corrFilter],
    queryFn: () => operationsService.events({ ...(corrFilter ? { correlation_id: corrFilter } : {}), limit: 50 }),
    enabled: tab === "events",
  });

  const invalidateOps = () => queryClient.invalidateQueries({ queryKey: ["operations"] });

  const evalMut = useMutation({
    mutationFn: () => operationsService.evaluateIncidents(windowHours),
    onSuccess: (res) => {
      toast.success(`Evaluated platform signals (${res.evaluated} incident(s) checked).`);
      invalidateOps();
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Incident evaluation failed."),
  });

  const incActionMut = useMutation({
    mutationFn: ({ id, action }) => {
      if (action === "ack") return operationsService.acknowledgeIncident(id, "Acknowledged from Operations Center");
      return operationsService.resolveIncident(id, "Resolved from Operations Center");
    },
    onSuccess: () => {
      toast.success("Incident updated.");
      invalidateOps();
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Unable to update incident."),
  });

  const recoveryMut = useMutation({
    mutationFn: () => operationsService.runSafeRecovery(),
    onSuccess: (res) => {
      toast.success(
        `Recovery cycle complete: ${res.investigations_recovered} inv, ${res.workflows_recovered} wf, ${res.connector_syncs_recovered} sync.`
      );
      invalidateOps();
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Recovery cycle failed."),
  });

  const resetBreakerMut = useMutation({
    mutationFn: (key) => operationsService.resetBreaker(key),
    onSuccess: () => {
      toast.success("Circuit breaker reset to closed.");
      invalidateOps();
    },
    onError: (e) => toast.error(e?.response?.data?.detail || "Failed to reset breaker."),
  });

  const ov = overviewQ.data;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="OPERATIONS · RELIABILITY & OBSERVABILITY"
        title="Operational Intelligence Center"
        subtitle="Real-time agent health, structured telemetry, circuit breakers, safe recovery, and technical incident management."
        actions={
          <div className="flex items-center gap-2">
            <select
              value={windowHours}
              onChange={(e) => setWindowHours(Number(e.target.value))}
              className="text-xs rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
            >
              <option value={1}>Last 1h</option>
              <option value={24}>Last 24h</option>
              <option value={168}>Last 7d</option>
            </select>
            <button
              onClick={invalidateOps}
              aria-label="Refresh operations center"
              className="p-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
            >
              <RefreshCw size={15} />
            </button>
          </div>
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

        {tab === "overview" && (
          overviewQ.isLoading ? <CardSkeleton /> : overviewQ.isError ? (
            <ErrorState message="Couldn't load operational overview." onRetry={overviewQ.refetch} />
          ) : ov && (
            <div className="space-y-5">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <StatusBadge label={`Platform: ${ov.overall_health}`} tone={healthTone[ov.overall_health] || "info"} />
                <span className="px-2.5 py-1 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200">
                  {ov.provider_status?.status_label}
                </span>
                <span className="px-2.5 py-1 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200">
                  Broker: {ov.realtime_broker?.mode}{ov.realtime_broker?.degraded ? " (degraded)" : ""} · {ov.realtime_broker?.active_connections ?? 0} WS
                </span>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {[
                  { label: "Active Incidents", value: ov.active_incidents_count },
                  { label: "Healthy / Total Agents", value: `${ov.agents_healthy} / ${ov.agents_total}` },
                  { label: "Success Rate", value: ov.execution_success_rate_pct != null ? `${ov.execution_success_rate_pct}%` : "No data" },
                  { label: "Avg Duration", value: ov.avg_execution_duration_ms != null ? `${ov.avg_execution_duration_ms}ms` : "No data" },
                  { label: "Failed Executions", value: ov.executions_failed },
                  { label: "Retried Executions", value: ov.executions_retried },
                  { label: "Open Circuit Breakers", value: ov.circuit_breakers_open },
                  { label: "Dead-Letter Items", value: ov.dead_letter_count },
                ].map((k) => (
                  <div key={k.label} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                    <p className="text-[11px] text-slate-400">{k.label}</p>
                    <p className="text-lg font-semibold text-slate-900 dark:text-white tabular-nums">{k.value}</p>
                  </div>
                ))}
              </div>
            </div>
          )
        )}

        {tab === "agents" && (
          agentsQ.isLoading ? <CardSkeleton /> : agentsQ.isError ? (
            <ErrorState message="Couldn't load agent monitoring metrics." onRetry={agentsQ.refetch} />
          ) : (agentsQ.data?.items || []).length === 0 ? (
            <EmptyState title="No registered agents found" />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs min-w-[720px]">
                <thead>
                  <tr className="text-left text-[11px] uppercase text-slate-400 border-b border-slate-200 dark:border-slate-800">
                    <th className="py-2 pr-3">Agent</th>
                    <th className="py-2 pr-3">Health</th>
                    <th className="py-2 pr-3">Runs</th>
                    <th className="py-2 pr-3">Failed</th>
                    <th className="py-2 pr-3">Success %</th>
                    <th className="py-2 pr-3">Avg / P95</th>
                    <th className="py-2 pr-3">Stalled</th>
                  </tr>
                </thead>
                <tbody>
                  {agentsQ.data.items.map((a) => (
                    <tr key={a.agent_key} className="border-b border-slate-100 dark:border-slate-800/60">
                      <td className="py-2.5 pr-3 font-medium text-slate-800 dark:text-slate-100">{a.name}</td>
                      <td className="py-2.5 pr-3"><StatusBadge label={a.health_state} tone={healthTone[a.health_state] || "info"} /></td>
                      <td className="py-2.5 pr-3 tabular-nums">{a.executions_total}</td>
                      <td className="py-2.5 pr-3 tabular-nums">{a.executions_failed}</td>
                      <td className="py-2.5 pr-3 tabular-nums">{a.success_rate_pct != null ? `${a.success_rate_pct}%` : "—"}</td>
                      <td className="py-2.5 pr-3 tabular-nums">
                        {a.avg_duration_ms != null ? `${a.avg_duration_ms}ms / ${a.p95_duration_ms ?? "—"}ms` : "—"}
                      </td>
                      <td className="py-2.5 pr-3 tabular-nums">{a.stalled_investigations}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        )}

        {tab === "executions" && (
          executionsQ.isLoading ? <CardSkeleton /> : executionsQ.isError ? (
            <ErrorState message="Couldn't load execution history." onRetry={executionsQ.refetch} />
          ) : (executionsQ.data?.items || []).length === 0 ? (
            <EmptyState title="No executions recorded in this window" subtitle="Agent execution runs will appear here as they run." />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs min-w-[720px]">
                <thead>
                  <tr className="text-left text-[11px] uppercase text-slate-400 border-b border-slate-200 dark:border-slate-800">
                    <th className="py-2 pr-3">Agent</th>
                    <th className="py-2 pr-3">Status</th>
                    <th className="py-2 pr-3">Trigger</th>
                    <th className="py-2 pr-3">Attempt</th>
                    <th className="py-2 pr-3">Duration</th>
                    <th className="py-2 pr-3">Correlation</th>
                    <th className="py-2 pr-3">Summary / Error</th>
                  </tr>
                </thead>
                <tbody>
                  {executionsQ.data.items.map((ex) => (
                    <tr key={ex.id} className="border-b border-slate-100 dark:border-slate-800/60">
                      <td className="py-2.5 pr-3 font-medium text-slate-800 dark:text-slate-100">{ex.agent_key}</td>
                      <td className="py-2.5 pr-3">
                        <StatusBadge
                          label={ex.status}
                          tone={ex.status === "succeeded" ? "success" : ex.status === "failed" ? "danger" : "warning"}
                        />
                      </td>
                      <td className="py-2.5 pr-3 text-slate-500">{ex.trigger_type}</td>
                      <td className="py-2.5 pr-3 tabular-nums">{ex.attempt}</td>
                      <td className="py-2.5 pr-3 tabular-nums">{ex.duration_ms != null ? `${ex.duration_ms}ms` : "—"}</td>
                      <td className="py-2.5 pr-3 font-mono text-[11px] text-slate-400">{(ex.correlation_id || "").slice(0, 12)}</td>
                      <td className="py-2.5 pr-3 text-slate-500 max-w-[260px] truncate">{ex.error_message || ex.summary || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        )}

        {tab === "incidents" && (
          <div className="space-y-4">
            {isAdmin && (
              <div className="flex justify-end">
                <button
                  onClick={() => evalMut.mutate()}
                  disabled={evalMut.isPending}
                  className="px-3 py-1.5 rounded-lg text-xs font-medium text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-50"
                >
                  {evalMut.isPending ? "Evaluating..." : "Evaluate Technical Incidents"}
                </button>
              </div>
            )}
            {incidentsQ.isLoading ? <CardSkeleton /> : incidentsQ.isError ? (
              <ErrorState message="Couldn't load operational incidents." onRetry={incidentsQ.refetch} />
            ) : (incidentsQ.data?.items || []).length === 0 ? (
              <EmptyState title="No operational incidents" subtitle="Technical incidents appear here only on repeated failures, outages, or stalled operations." />
            ) : (
              <div className="space-y-2.5">
                {incidentsQ.data.items.map((inc) => (
                  <div key={inc.incident_key} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusBadge label={inc.severity} tone={sevTone[inc.severity] || "info"} />
                        <StatusBadge label={inc.status} tone={inc.status === "resolved" ? "success" : "warning"} />
                        <span className="text-[11px] text-slate-400">{inc.category} · ×{inc.occurrence_count}</span>
                      </div>
                      <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{inc.title}</p>
                      <p className="text-xs text-slate-500 dark:text-slate-400">{inc.description}</p>
                    </div>
                    {isAdmin && inc.status !== "resolved" && (
                      <div className="flex items-center gap-2 shrink-0">
                        {inc.status === "open" && (
                          <button
                            onClick={() => incActionMut.mutate({ id: inc.id, action: "ack" })}
                            className="px-2.5 py-1 rounded-lg text-xs border border-amber-300 text-amber-700 dark:text-amber-300"
                          >
                            Acknowledge
                          </button>
                        )}
                        <button
                          onClick={() => incActionMut.mutate({ id: inc.id, action: "resolve" })}
                          className="px-2.5 py-1 rounded-lg text-xs text-white bg-emerald-600"
                        >
                          Resolve
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {tab === "recovery" && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs text-emerald-700 dark:text-emerald-300">
                <ShieldCheck size={14} /> Idempotency protection active · non-idempotent business actions are never auto-replayed
              </div>
              {isAdmin && (
                <button
                  onClick={() => recoveryMut.mutate()}
                  disabled={recoveryMut.isPending}
                  className="px-3 py-1.5 rounded-lg text-xs font-medium text-white bg-purple-600 hover:bg-purple-700 disabled:opacity-50"
                >
                  {recoveryMut.isPending ? "Recovering..." : "Run Safe Recovery Cycle"}
                </button>
              )}
            </div>
            {recoveryQ.isLoading ? <CardSkeleton /> : recoveryQ.isError ? (
              <ErrorState message="Couldn't load recovery status." onRetry={recoveryQ.refetch} />
            ) : recoveryQ.data && (
              <div className="space-y-4">
                <div>
                  <p className="text-xs font-semibold text-slate-700 dark:text-slate-200 mb-2">Circuit Breakers</p>
                  {recoveryQ.data.circuit_breakers.length === 0 ? (
                    <p className="text-xs text-slate-400">No external dependency circuit breakers tripped yet.</p>
                  ) : (
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                      {recoveryQ.data.circuit_breakers.map((b) => (
                        <div key={b.breaker_key} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 flex items-center justify-between">
                          <div className="text-xs">
                            <p className="font-semibold text-slate-800 dark:text-slate-100">{b.dependency_name}</p>
                            <p className="text-slate-400">State: {b.state} · Failures: {b.failure_count}/{b.failure_threshold}</p>
                          </div>
                          {isAdmin && b.state !== "closed" && (
                            <button
                              onClick={() => resetBreakerMut.mutate(b.breaker_key)}
                              className="px-2.5 py-1 rounded-lg text-xs border border-slate-300 dark:border-slate-600"
                            >
                              Reset
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div>
                  <p className="text-xs font-semibold text-slate-700 dark:text-slate-200 mb-2">
                    Recent Recovery Attempts (Dead-letter: {recoveryQ.data.dead_letter_count})
                  </p>
                  {recoveryQ.data.attempts.length === 0 ? (
                    <EmptyState title="No recovery attempts recorded" />
                  ) : (
                    <div className="space-y-1.5 text-xs">
                      {recoveryQ.data.attempts.slice(0, 15).map((a) => (
                        <div key={a.attempt_uid} className="rounded-lg bg-slate-50 dark:bg-slate-900/60 px-3 py-2 flex items-center justify-between gap-2">
                          <span className="font-medium text-slate-700 dark:text-slate-200">{a.operation_type} ({a.entity_type}#{a.entity_id})</span>
                          <span className="text-slate-400">{a.status} · attempt {a.attempt_number}/{a.max_attempts} · backoff {a.backoff_ms}ms</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        )}

        {tab === "events" && (
          <div className="space-y-3">
            <input
              value={corrFilter}
              onChange={(e) => setCorrFilter(e.target.value)}
              placeholder="Filter by correlation_id..."
              className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 w-full sm:w-80"
            />
            {eventsQ.isLoading ? <CardSkeleton /> : eventsQ.isError ? (
              <ErrorState message="Couldn't load telemetry events." onRetry={eventsQ.refetch} />
            ) : (eventsQ.data?.items || []).length === 0 ? (
              <EmptyState title="No telemetry events recorded yet" />
            ) : (
              <div className="space-y-1.5 text-xs max-h-[380px] overflow-y-auto pr-1">
                {eventsQ.data.items.map((ev) => (
                  <div key={ev.event_uid} className="rounded-lg border border-slate-200 dark:border-slate-800 px-3 py-2 flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <StatusBadge label={ev.severity} tone={sevTone[ev.severity] || "info"} />
                      <span className="font-medium text-slate-800 dark:text-slate-100">{ev.event_type}</span>
                      <span className="text-slate-400">· {ev.source_component}</span>
                    </div>
                    <div className="flex items-center gap-2 text-[11px] text-slate-400 tabular-nums">
                      <span>{ev.status}</span>
                      {ev.duration_ms != null && <span>· {ev.duration_ms}ms</span>}
                      {ev.prompt_tokens != null ? <span>· {ev.prompt_tokens} tok</span> : <span>· LLM n/a</span>}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </GlassCard>

      <div className="flex items-center gap-2 text-[11px] text-slate-400">
        <CheckCircle2 size={12} /> Telemetry excludes credentials, JWTs, DSNs, and unredacted prompts. Missing metrics are displayed as unavailable, never fabricated as zero.
      </div>
    </div>
  );
}
