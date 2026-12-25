import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  GitBranch, Play, RotateCcw, XCircle, RefreshCw, Layers, Clock3,
  PauseCircle, CheckCircle2, AlertTriangle, ExternalLink, ScrollText,
} from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, ErrorState, EmptyState } from "../../components/common/States";
import { workflowService } from "../../services/workflowService";
import { approvalService } from "../../services/approvalService";
import { actionService } from "../../services/actionService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";

const STATUS_TONE = {
  draft: "info",
  pending: "warning",
  running: "info",
  paused: "warning",
  completed: "success",
  failed: "danger",
  cancelled: "warning",
  expired: "warning",
};

const STEP_TONE = {
  pending: "warning",
  running: "info",
  retrying: "warning",
  completed: "success",
  skipped: "info",
  failed: "danger",
  cancelled: "warning",
};

function apiErrorMessage(err, fallback) {
  return err?.response?.data?.message || err?.response?.data?.detail || err?.message || fallback;
}

export default function Workflows() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const isAdminOrRM = ["admin", "regional_manager"].includes(user?.role);
  const queryClient = useQueryClient();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();

  const initialId = searchParams.get("id") ? Number(searchParams.get("id")) : null;
  const [tab, setTab] = useState("instances"); // instances | definitions
  const [statusFilter, setStatusFilter] = useState(searchParams.get("status") || "");
  const [selectedId, setSelectedId] = useState(initialId);
  const [confirmOp, setConfirmOp] = useState(null); // { id, op }
  const [cancelReason, setCancelReason] = useState("");

  useEffect(() => {
    const idParam = searchParams.get("id");
    if (idParam && Number(idParam) !== selectedId) setSelectedId(Number(idParam));
  }, [searchParams, selectedId]);

  const defsQ = useQuery({
    queryKey: ["workflows", "definitions"],
    queryFn: () => workflowService.definitions({ page_size: 100 }),
  });
  const listQ = useQuery({
    queryKey: ["workflows", "instances", statusFilter],
    queryFn: () => workflowService.list({
      ...(statusFilter ? { status: statusFilter } : {}),
      page_size: 100,
    }),
  });
  const detailQ = useQuery({
    queryKey: ["workflows", "detail", selectedId],
    queryFn: () => workflowService.detail(selectedId),
    enabled: Boolean(selectedId),
  });
  const linkedApprovalsQ = useQuery({
    queryKey: ["approvals", "by-workflow", selectedId],
    queryFn: () => approvalService.list({ workflow_instance_id: selectedId }),
    enabled: Boolean(selectedId),
  });
  const linkedActionsQ = useQuery({
    queryKey: ["actions", "by-workflow", selectedId],
    queryFn: () => actionService.list({ page_size: 100 }),
    enabled: Boolean(selectedId),
    select: (rows) => (rows || []).filter((a) => a.source_workflow_instance_id === selectedId),
  });

  const defById = useMemo(() => {
    const m = {};
    for (const d of defsQ.data || []) m[d.id] = d;
    return m;
  }, [defsQ.data]);

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ["workflows"] });
    queryClient.invalidateQueries({ queryKey: ["approvals"] });
    queryClient.invalidateQueries({ queryKey: ["actions"] });
    queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
  };

  const opMut = useMutation({
    mutationFn: ({ id, op, reason }) => {
      if (op === "start") return workflowService.start(id);
      if (op === "retry") return workflowService.retry(id);
      if (op === "cancel") return workflowService.cancel(id, reason);
      throw new Error("Unsupported workflow operation");
    },
    onSuccess: (data, vars) => {
      refreshAll();
      setConfirmOp(null);
      setCancelReason("");
      toast.success(`Workflow #${vars.id} → ${data.status.replace(/_/g, " ")}.`);
    },
    onError: (err) => toast.error(apiErrorMessage(err, "Workflow action failed.")),
  });

  const toggleDefMut = useMutation({
    mutationFn: ({ id, is_active }) => workflowService.toggleDefinition(id, is_active),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["workflows", "definitions"] });
      toast.success("Workflow definition status updated.");
    },
    onError: (err) => toast.error(apiErrorMessage(err, "Could not update definition.")),
  });

  const selectInstance = (id) => {
    setSelectedId(id);
    setConfirmOp(null);
    setCancelReason("");
    const next = new URLSearchParams(searchParams);
    next.set("id", String(id));
    setSearchParams(next, { replace: true });
  };

  const rows = listQ.data || [];

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="ORCHESTRATION · PERSISTENT STATE MACHINE"
        title="Workflows"
        subtitle="Track operational workflow instances across agent steps, approval checkpoints, linked safe actions, retries, and append-only audit history."
        actions={
          <button
            onClick={refreshAll}
            className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-medium border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
          >
            <RefreshCw size={14} /> Refresh
          </button>
        }
      />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex bg-slate-100 dark:bg-slate-800/60 rounded-lg p-1 gap-0.5">
          {[
            { key: "instances", label: "Workflow Instances", icon: GitBranch },
            { key: "definitions", label: "Definitions", icon: Layers },
          ].map((t) => (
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

        {tab === "instances" && (
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            aria-label="Filter workflow status"
            className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
          >
            <option value="">All statuses</option>
            {["draft", "pending", "running", "paused", "completed", "failed", "cancelled", "expired"].map((st) => (
              <option key={st} value={st}>{st}</option>
            ))}
          </select>
        )}
      </div>

      {tab === "instances" ? (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
          <GlassCard className="p-4 lg:col-span-2 space-y-2.5">
            {listQ.isLoading ? <CardSkeleton /> : listQ.isError ? (
              <ErrorState message="Couldn't load workflow instances." onRetry={listQ.refetch} />
            ) : rows.length === 0 ? (
              <EmptyState title="No workflow instances yet" subtitle="Workflow instances created via API or recommendations appear here with live state updates." />
            ) : rows.map((wf) => {
              const def = defById[wf.workflow_definition_id];
              const isPausedApproval = wf.status === "paused";
              return (
                <button
                  key={wf.id}
                  onClick={() => selectInstance(wf.id)}
                  className={`w-full text-left rounded-xl border p-3.5 transition-all ${
                    selectedId === wf.id
                      ? "border-blue-400 bg-blue-50/40 dark:bg-blue-500/10"
                      : "border-slate-200 dark:border-slate-800 hover:bg-slate-50/70 dark:hover:bg-slate-900/50"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[11px] text-slate-400">WF #{wf.id}</span>
                      <StatusBadge
                        label={isPausedApproval ? "paused · awaiting approval" : wf.status}
                        tone={STATUS_TONE[wf.status] || "info"}
                      />
                      {wf.current_step && (
                        <span className="font-mono text-[11px] px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300">
                          step: {wf.current_step}
                        </span>
                      )}
                    </div>
                    {wf.created_at && (
                      <span className="text-[11px] text-slate-400">
                        {new Date(wf.created_at).toLocaleString("en-IN")}
                      </span>
                    )}
                  </div>
                  <p className="font-medium text-sm text-slate-900 dark:text-white mt-1.5">
                    {def ? `${def.name} (v${def.version})` : `Definition #${wf.workflow_definition_id}`}
                  </p>
                  <div className="flex flex-wrap items-center gap-3 mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                    {wf.outlet_id != null && <span>outlet #{wf.outlet_id}</span>}
                    {wf.recommendation_id != null && <span>rec #{wf.recommendation_id}</span>}
                    {wf.error_details && <span className="text-rose-500 truncate max-w-[320px]">{wf.error_details}</span>}
                  </div>
                </button>
              );
            })}
          </GlassCard>

          <GlassCard className="p-4 space-y-4">
            {!selectedId ? (
              <EmptyState title="Select a workflow" subtitle="Inspect steps, approval checkpoint status, linked actions, and audit history." />
            ) : detailQ.isLoading ? <CardSkeleton /> : detailQ.isError ? (
              <ErrorState message="Couldn't load workflow detail." onRetry={detailQ.refetch} />
            ) : (() => {
              const d = detailQ.data;
              const def = defById[d.workflow_definition_id];
              const canStart = ["draft", "pending"].includes(d.status);
              const canRetry = d.status === "failed" && isAdminOrRM;
              const canCancel = ["draft", "pending", "paused", "failed"].includes(d.status);
              const linkedApprovals = linkedApprovalsQ.data || [];
              const linkedActions = linkedActionsQ.data || [];

              return (
                <>
                  <div>
                    <div className="flex flex-wrap items-center gap-2 mb-1">
                      <span className="font-mono text-[11px] text-slate-400">Workflow #{d.id}</span>
                      <StatusBadge
                        label={d.status === "paused" ? "paused · approval checkpoint" : d.status}
                        tone={STATUS_TONE[d.status] || "info"}
                      />
                    </div>
                    <h3 className="font-semibold text-slate-900 dark:text-white">
                      {def ? `${def.name} (v${def.version})` : `Definition #${d.workflow_definition_id}`}
                    </h3>
                  </div>

                  {d.status === "paused" && (
                    <div className="rounded-lg border border-amber-200 dark:border-amber-500/30 bg-amber-50/70 dark:bg-amber-500/10 p-2.5 text-xs text-amber-800 dark:text-amber-300 flex items-start gap-2">
                      <PauseCircle size={15} className="shrink-0 mt-0.5" />
                      <div>
                        <strong>Waiting for Human Approval</strong>
                        <p className="mt-0.5">This workflow is safely paused (not failed). Final approval resumes execution from step <code className="font-mono">{d.current_step}</code>.</p>
                      </div>
                    </div>
                  )}

                  {d.status === "failed" && d.error_details && (
                    <div className="rounded-lg border border-rose-200 dark:border-rose-500/30 bg-rose-50/70 dark:bg-rose-500/10 p-2.5 text-xs text-rose-700 dark:text-rose-300 flex items-start gap-2">
                      <AlertTriangle size={15} className="shrink-0 mt-0.5" />
                      <span>{d.error_details}</span>
                    </div>
                  )}

                  <div className="rounded-xl bg-slate-50 dark:bg-slate-900/60 p-3 text-xs space-y-1">
                    <p><span className="text-slate-400">Current step:</span> <span className="font-mono">{d.current_step || "—"}</span></p>
                    <p><span className="text-slate-400">Outlet:</span> {d.outlet_id != null ? `#${d.outlet_id}` : "Network-wide"}</p>
                    {d.started_at && <p><span className="text-slate-400">Started:</span> {new Date(d.started_at).toLocaleString("en-IN")}</p>}
                    {d.paused_at && <p><span className="text-slate-400">Paused:</span> {new Date(d.paused_at).toLocaleString("en-IN")}</p>}
                    {d.completed_at && <p><span className="text-slate-400">Completed:</span> {new Date(d.completed_at).toLocaleString("en-IN")}</p>}
                    <p><span className="text-slate-400">Correlation:</span> <span className="font-mono text-[10px]">{d.correlation_id?.slice(0, 16)}…</span></p>
                  </div>

                  {/* Cross-entity Navigation */}
                  <div className="flex flex-wrap gap-1.5 text-[11px]">
                    {d.recommendation_id && (
                      <Link to={`/app/recommendations?id=${d.recommendation_id}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800">
                        <ExternalLink size={11} /> Recommendation #{d.recommendation_id}
                      </Link>
                    )}
                    {linkedApprovals.map((ap) => (
                      <Link key={ap.id} to={`/app/approvals?id=${ap.id}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-amber-200 dark:border-amber-500/30 text-amber-700 dark:text-amber-300 hover:bg-amber-50 dark:hover:bg-amber-500/10">
                        <ExternalLink size={11} /> Approval {ap.request_number} ({ap.status.replace(/_/g, " ")})
                      </Link>
                    ))}
                    {linkedActions.map((act) => (
                      <Link key={act.id} to={`/app/actions?id=${act.id}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-blue-200 dark:border-blue-500/30 text-blue-700 dark:text-blue-300 hover:bg-blue-50 dark:hover:bg-blue-500/10">
                        <ExternalLink size={11} /> Action #{act.id} ({act.status.replace(/_/g, " ")})
                      </Link>
                    ))}
                    {d.correlation_id && (
                      <Link to={`/app/audit-trail?correlation_id=${encodeURIComponent(d.correlation_id)}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800">
                        <ScrollText size={11} /> Full Audit Trail
                      </Link>
                    )}
                  </div>

                  {(canStart || canRetry || canCancel) && (
                    <div className="space-y-2 border-t border-slate-100 dark:border-slate-800 pt-3">
                      {confirmOp?.id === d.id && confirmOp.op === "cancel" && (
                        <input
                          value={cancelReason}
                          onChange={(e) => setCancelReason(e.target.value)}
                          placeholder="Reason for cancellation"
                          className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5"
                        />
                      )}
                      {confirmOp?.id === d.id ? (
                        <div className="flex gap-2">
                          <button
                            onClick={() => opMut.mutate({ id: d.id, op: confirmOp.op, reason: cancelReason })}
                            disabled={opMut.isPending}
                            className="flex-1 text-xs font-medium px-3 py-1.5 rounded-lg text-white bg-blue-600"
                          >
                            Confirm {confirmOp.op}
                          </button>
                          <button onClick={() => setConfirmOp(null)} className="text-xs px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700">
                            Back
                          </button>
                        </div>
                      ) : (
                        <div className="flex flex-wrap gap-1.5">
                          {canStart && (
                            <button onClick={() => setConfirmOp({ id: d.id, op: "start" })} className="flex items-center gap-1 text-xs font-medium px-2.5 py-1.5 rounded-lg bg-blue-600 text-white">
                              <Play size={12} /> Start
                            </button>
                          )}
                          {canRetry && (
                            <button onClick={() => setConfirmOp({ id: d.id, op: "retry" })} className="flex items-center gap-1 text-xs font-medium px-2.5 py-1.5 rounded-lg border border-amber-300 text-amber-700 dark:text-amber-300">
                              <RotateCcw size={12} /> Retry Failed Step
                            </button>
                          )}
                          {canCancel && (
                            <button onClick={() => setConfirmOp({ id: d.id, op: "cancel" })} className="flex items-center gap-1 text-xs font-medium px-2.5 py-1.5 rounded-lg border border-rose-200 text-rose-600">
                              <XCircle size={12} /> Cancel
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  )}

                  {/* Step Executions */}
                  {(d.step_executions || []).length > 0 && (
                    <div className="border-t border-slate-100 dark:border-slate-800 pt-3 space-y-1.5">
                      <h4 className="text-xs font-semibold text-slate-700 dark:text-slate-200">Step Execution History</h4>
                      {d.step_executions.map((se) => (
                        <div key={se.id} className="text-[11px] rounded-lg bg-slate-50 dark:bg-slate-900/60 p-2 space-y-0.5">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono font-medium">{se.step_key} (#{se.attempt_number})</span>
                            <StatusBadge label={se.status} tone={STEP_TONE[se.status] || "info"} />
                          </div>
                          {se.output_data?.awaiting_approval && (
                            <p className="text-amber-600 dark:text-amber-400 flex items-center gap-1">
                              <Clock3 size={10} /> Approval checkpoint
                            </p>
                          )}
                          {se.status === "completed" && (
                            <p className="text-emerald-600 dark:text-emerald-400 flex items-center gap-1">
                              <CheckCircle2 size={10} /> Completed
                            </p>
                          )}
                          {se.error_details && <p className="text-rose-500">{se.error_details}</p>}
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Audit History */}
                  {(d.audit_history || []).length > 0 && (
                    <div className="border-t border-slate-100 dark:border-slate-800 pt-3 space-y-1 max-h-40 overflow-y-auto">
                      <h4 className="text-xs font-semibold text-slate-700 dark:text-slate-200">Audit Events</h4>
                      {d.audit_history.map((a) => (
                        <div key={a.id} className="text-[11px] text-slate-500 dark:text-slate-400">
                          <span className="font-mono text-blue-600 dark:text-blue-400">{a.event_name}</span>
                          {a.to_state ? ` → ${a.to_state}` : ""} · {a.actor_label}
                        </div>
                      ))}
                    </div>
                  )}
                </>
              );
            })()}
          </GlassCard>
        </div>
      ) : (
        <GlassCard className="p-5 space-y-3">
          <h2 className="font-semibold text-slate-900 dark:text-white">Workflow Definitions</h2>
          {defsQ.isLoading ? <CardSkeleton /> : (defsQ.data || []).length === 0 ? (
            <EmptyState title="No workflow definitions registered" />
          ) : (defsQ.data || []).map((d) => (
            <div key={d.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 dark:border-slate-800 p-3.5 text-xs">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-slate-900 dark:text-white">{d.name}</span>
                  <span className="font-mono text-slate-400">{d.key} v{d.version}</span>
                  <StatusBadge label={d.is_active ? "active" : "inactive"} tone={d.is_active ? "success" : "warning"} />
                </div>
                <p className="text-slate-500 dark:text-slate-400 mt-1">
                  category: {d.category} · {d.step_count} step(s){d.description ? ` · ${d.description}` : ""}
                </p>
              </div>
              {isAdmin && (
                <button
                  onClick={() => toggleDefMut.mutate({ id: d.id, is_active: !d.is_active })}
                  className="px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
                >
                  {d.is_active ? "Deactivate" : "Activate"}
                </button>
              )}
            </div>
          ))}
        </GlassCard>
      )}
    </div>
  );
}
