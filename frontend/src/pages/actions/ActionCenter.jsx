import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Play, Send, RotateCcw, Undo2, XCircle, RefreshCw, ShieldCheck, AlertTriangle,
  CheckCircle2, Clock3, Layers, FileText, ExternalLink, ScrollText, Search,
} from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { KPICard } from "../../components/common/KPICard";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, ErrorState, EmptyState } from "../../components/common/States";
import { actionService } from "../../services/actionService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";

const STATUS_TONE = {
  draft: "info",
  pending_approval: "warning",
  approved: "info",
  ready: "info",
  executing: "info",
  completed: "success",
  failed: "danger",
  partially_completed: "warning",
  compensation_pending: "warning",
  compensated: "warning",
  cancelled: "warning",
  expired: "warning",
};

const RISK_TONE = {
  low: "success",
  medium: "info",
  high: "warning",
  critical: "danger",
};

function apiErrorMessage(err, fallback) {
  return err?.response?.data?.message || err?.response?.data?.detail || err?.message || fallback;
}

export default function ActionCenter() {
  const { user } = useAuth();
  const isAdminOrRM = ["admin", "regional_manager"].includes(user?.role);
  const queryClient = useQueryClient();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();

  const [tab, setTab] = useState("actions"); // actions | po_drafts | registry
  const [statusFilter, setStatusFilter] = useState(searchParams.get("status") || "");
  const [searchTerm, setSearchTerm] = useState("");
  const [selectedId, setSelectedId] = useState(searchParams.get("id") ? Number(searchParams.get("id")) : null);
  const [confirmOp, setConfirmOp] = useState(null); // { id, op }
  const [reason, setReason] = useState("");

  useEffect(() => {
    const idParam = searchParams.get("id");
    if (idParam && Number(idParam) !== selectedId) setSelectedId(Number(idParam));
  }, [searchParams, selectedId]);

  const summaryQ = useQuery({ queryKey: ["actions", "summary"], queryFn: actionService.summary });
  const listQ = useQuery({
    queryKey: ["actions", "list", statusFilter],
    queryFn: () => actionService.list({ ...(statusFilter ? { status: statusFilter } : {}), page_size: 100 }),
  });
  const detailQ = useQuery({
    queryKey: ["actions", "detail", selectedId],
    queryFn: () => actionService.detail(selectedId),
    enabled: Boolean(selectedId),
  });
  const registryQ = useQuery({ queryKey: ["actions", "registry"], queryFn: actionService.registry });
  const poQ = useQuery({ queryKey: ["actions", "po_drafts"], queryFn: () => actionService.poDrafts() });

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ["actions"] });
    queryClient.invalidateQueries({ queryKey: ["approvals"] });
    queryClient.invalidateQueries({ queryKey: ["workflows"] });
    queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
  };

  const opMutation = useMutation({
    mutationFn: ({ id, op, reason: r }) => {
      if (op === "submit") return actionService.submit(id);
      if (op === "execute") return actionService.execute(id);
      if (op === "retry") return actionService.retry(id);
      if (op === "cancel") return actionService.cancel(id, r);
      if (op === "compensate") return actionService.compensate(id, r);
      throw new Error("Unsupported op");
    },
    onSuccess: (data, vars) => {
      refreshAll();
      setConfirmOp(null);
      setReason("");
      toast.success(`Action #${vars.id} → ${data.status.replace(/_/g, " ")}.`);
    },
    onError: (err) => {
      setConfirmOp(null);
      toast.error(apiErrorMessage(err, "Action operation failed."));
    },
  });

  const selectAction = (id) => {
    setSelectedId(id);
    setConfirmOp(null);
    setReason("");
    const sp = new URLSearchParams(searchParams);
    sp.set("id", String(id));
    setSearchParams(sp, { replace: true });
  };

  const s = summaryQ.data || {};
  const qLower = searchTerm.trim().toLowerCase();
  const rows = (listQ.data || []).filter((a) => {
    if (!qLower) return true;
    return (
      String(a.id).includes(qLower) ||
      a.title?.toLowerCase().includes(qLower) ||
      a.action_type?.toLowerCase().includes(qLower)
    );
  });

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="CONTROLLED EXECUTION · VERIFIED & AUDITED"
        title="Action Center"
        subtitle="Execute approved internal actions with payload-hash verification, idempotency, attempt history, and drift-checked compensation."
        actions={
          <button
            onClick={refreshAll}
            aria-label="Refresh actions"
            className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-medium border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
          >
            <RefreshCw size={14} /> Refresh
          </button>
        }
      />

      <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-7 gap-3">
        <KPICard label="Total" value={s.total ?? 0} icon={Layers} color="#6366f1" />
        <KPICard label="Pending Approval" value={s.pending_approval ?? 0} icon={Clock3} color="#f59e0b" />
        <KPICard label="Ready" value={s.ready ?? 0} icon={ShieldCheck} color="#3b82f6" />
        <KPICard label="Executing" value={s.executing ?? 0} icon={Play} color="#06b6d4" />
        <KPICard label="Completed" value={s.completed ?? 0} icon={CheckCircle2} color="#10b981" />
        <KPICard label="Failed" value={s.failed ?? 0} icon={XCircle} color="#f43f5e" up={(s.failed ?? 0) === 0} />
        <KPICard label="Intervention" value={s.requires_intervention ?? 0} icon={AlertTriangle} color="#ef4444" up={(s.requires_intervention ?? 0) === 0} />
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap bg-slate-100 dark:bg-slate-800/60 rounded-lg p-1 gap-0.5">
          {[
            { key: "actions", label: "Action Records", icon: Layers },
            { key: "po_drafts", label: "PO Drafts (Internal)", icon: FileText },
            { key: "registry", label: "Action Registry", icon: ShieldCheck },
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

        {tab === "actions" && (
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400" />
              <input
                value={searchTerm}
                onChange={(e) => setSearchTerm(e.target.value)}
                placeholder="Search actions..."
                aria-label="Search actions"
                className="pl-8 pr-3 py-2 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
              />
            </div>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label="Filter action status"
              className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
            >
              <option value="">All statuses</option>
              {["draft", "pending_approval", "approved", "ready", "executing", "completed", "failed", "compensated", "cancelled", "expired"].map((st) => (
                <option key={st} value={st}>{st.replace(/_/g, " ")}</option>
              ))}
            </select>
          </div>
        )}
      </div>

      {tab === "actions" && (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
          <GlassCard className="p-4 lg:col-span-2 space-y-2.5">
            {listQ.isLoading ? <CardSkeleton /> : listQ.isError ? (
              <ErrorState message="Couldn't load action records." onRetry={listQ.refetch} />
            ) : rows.length === 0 ? (
              <EmptyState title="No actions recorded yet" subtitle="Propose an action from Recommendations or run a workflow with an action_execution step." />
            ) : rows.map((a) => (
              <button
                key={a.id}
                onClick={() => selectAction(a.id)}
                className={`w-full text-left rounded-xl border p-3.5 transition-all ${
                  selectedId === a.id
                    ? "border-blue-400 bg-blue-50/40 dark:bg-blue-500/10"
                    : "border-slate-200 dark:border-slate-800 hover:bg-slate-50/70 dark:hover:bg-slate-900/50"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-[11px] text-slate-400">#{a.id}</span>
                    <StatusBadge label={`exec: ${a.status.replace(/_/g, " ")}`} tone={STATUS_TONE[a.status] || "info"} />
                    {a.approval_status && (
                      <StatusBadge label={`approval: ${a.approval_status.replace(/_/g, " ")}`} tone={a.approval_status === "approved" ? "success" : "warning"} />
                    )}
                    <StatusBadge label={`risk: ${a.risk_class}`} tone={RISK_TONE[a.risk_class] || "info"} />
                  </div>
                  {a.manual_intervention_required && <StatusBadge label="manual intervention" tone="danger" />}
                </div>
                <p className="font-medium text-sm text-slate-900 dark:text-white mt-1.5">{a.title}</p>
                <div className="flex flex-wrap items-center gap-3 mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                  <span className="font-mono">{a.action_type}</span>
                  {a.outlet_id != null && <span>outlet #{a.outlet_id}</span>}
                  {a.source_recommendation_id && <span>rec #{a.source_recommendation_id}</span>}
                  {a.source_workflow_instance_id && <span>workflow #{a.source_workflow_instance_id}</span>}
                  {a.requester_id != null && <span>req by user #{a.requester_id}</span>}
                  {a.estimated_cost != null && <span>INR {Number(a.estimated_cost).toLocaleString("en-IN")}</span>}
                  {a.updated_at && <span>{new Date(a.updated_at).toLocaleString("en-IN")}</span>}
                </div>
              </button>
            ))}
          </GlassCard>

          <GlassCard className="p-4 space-y-4">
            {!selectedId ? (
              <EmptyState title="Select an action" subtitle="Inspect payload hash, approval snapshot, verification result, and logs." />
            ) : detailQ.isLoading ? <CardSkeleton /> : detailQ.isError ? (
              <ErrorState message="Couldn't load action details." onRetry={detailQ.refetch} />
            ) : (() => {
              const d = detailQ.data;
              const canSubmit = d.status === "draft";
              const canExec = ["approved", "ready"].includes(d.status) && (d.risk_class !== "high" || isAdminOrRM);
              const canRetry = d.status === "failed" && isAdminOrRM;
              const canCancel = ["draft", "pending_approval", "approved", "ready", "failed"].includes(d.status) && (user?.role === "admin" || d.requester_id === user?.id);
              const canComp = d.status === "completed" && d.reversible && isAdminOrRM;

              return (
                <>
                  <div>
                    <div className="flex flex-wrap items-center gap-2 mb-1">
                      <span className="font-mono text-[11px] text-slate-400">Action #{d.id}</span>
                      <StatusBadge label={d.status.replace(/_/g, " ")} tone={STATUS_TONE[d.status] || "info"} />
                    </div>
                    <h3 className="font-semibold text-slate-900 dark:text-white">{d.title}</h3>
                    {d.description && <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{d.description}</p>}
                  </div>

                  {d.manual_intervention_required && (
                    <div className="rounded-lg border border-rose-200 dark:border-rose-500/30 bg-rose-50/70 dark:bg-rose-500/10 p-2.5 text-xs text-rose-700 dark:text-rose-300">
                      <strong>Manual Intervention Required:</strong> {d.manual_intervention_reason || "Verify target state before proceeding."}
                    </div>
                  )}

                  <div className="rounded-xl bg-slate-50 dark:bg-slate-900/60 p-3 text-xs space-y-1">
                    <p><span className="text-slate-400">Type:</span> <span className="font-mono">{d.action_type}</span></p>
                    <p><span className="text-slate-400">Outlet:</span> {d.outlet_id != null ? `#${d.outlet_id}` : "Network-wide"}</p>
                    {d.requester_id != null && <p><span className="text-slate-400">Requester:</span> user #{d.requester_id}</p>}
                    <p><span className="text-slate-400">Approval status:</span> {d.approval_status || (d.requires_approval ? "not submitted" : "not required (low risk)")}</p>
                    <p><span className="text-slate-400">Payload hash:</span> <span className="font-mono text-[10px] break-all">{d.payload_hash?.slice(0, 24)}…</span></p>
                    <p><span className="text-slate-400">Reversible:</span> {d.reversible ? "Yes (drift-checked)" : "No"}</p>
                    {d.created_at && <p><span className="text-slate-400">Created:</span> {new Date(d.created_at).toLocaleString("en-IN")}</p>}
                    {d.completed_at && <p><span className="text-slate-400">Completed:</span> {new Date(d.completed_at).toLocaleString("en-IN")}</p>}
                  </div>

                  {/* Cross-entity Links */}
                  <div className="flex flex-wrap gap-1.5 text-[11px]">
                    {d.source_recommendation_id && (
                      <Link to={`/app/recommendations?id=${d.source_recommendation_id}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800">
                        <ExternalLink size={11} /> Rec #{d.source_recommendation_id}
                      </Link>
                    )}
                    {d.source_workflow_instance_id && (
                      <Link to={`/app/workflows?id=${d.source_workflow_instance_id}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800">
                        <ExternalLink size={11} /> Workflow #{d.source_workflow_instance_id}
                      </Link>
                    )}
                    {d.approval_request_id && (
                      <Link to={`/app/approvals?id=${d.approval_request_id}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-amber-200 dark:border-amber-500/30 text-amber-700 dark:text-amber-300 hover:bg-amber-50 dark:hover:bg-amber-500/10">
                        <ExternalLink size={11} /> Approval #{d.approval_request_id}
                      </Link>
                    )}
                    {d.correlation_id && (
                      <Link to={`/app/audit-trail?correlation_id=${encodeURIComponent(d.correlation_id)}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800">
                        <ScrollText size={11} /> Audit Trail
                      </Link>
                    )}
                  </div>

                  {d.payload && Object.keys(d.payload).length > 0 && (
                    <div className="border-t border-slate-100 dark:border-slate-800 pt-3">
                      <h4 className="text-xs font-semibold text-slate-700 dark:text-slate-200 mb-1">Proposal Payload</h4>
                      <pre className="text-[10px] font-mono bg-slate-50 dark:bg-slate-900/60 p-2 rounded-lg overflow-x-auto max-h-32">
                        {JSON.stringify(d.payload, null, 2)}
                      </pre>
                    </div>
                  )}

                  {d.policy_snapshot && Object.keys(d.policy_snapshot).length > 0 && (
                    <div className="rounded-lg bg-slate-50 dark:bg-slate-900/60 p-2.5 text-[11px] text-slate-500 dark:text-slate-400">
                      <strong className="text-slate-700 dark:text-slate-200">Policy Snapshot:</strong>{" "}
                      {d.policy_snapshot.name} (v{d.policy_snapshot.version}) · roles: {(d.policy_snapshot.approver_roles || []).join(" → ")}
                    </div>
                  )}

                  {(canSubmit || canExec || canRetry || canCancel || canComp) && (
                    <div className="space-y-2 border-t border-slate-100 dark:border-slate-800 pt-3">
                      <input
                        value={reason}
                        onChange={(e) => setReason(e.target.value)}
                        placeholder="Optional reason / notes"
                        className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5"
                      />
                      {confirmOp?.id === d.id ? (
                        <div className="flex items-center gap-2">
                          <button
                            onClick={() => opMutation.mutate({ id: d.id, op: confirmOp.op, reason })}
                            disabled={opMutation.isPending}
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
                          {canSubmit && (
                            <button onClick={() => setConfirmOp({ id: d.id, op: "submit" })} className="flex items-center gap-1 text-xs font-medium px-2.5 py-1.5 rounded-lg bg-blue-600 text-white">
                              <Send size={12} /> Submit
                            </button>
                          )}
                          {canExec && (
                            <button onClick={() => setConfirmOp({ id: d.id, op: "execute" })} className="flex items-center gap-1 text-xs font-medium px-2.5 py-1.5 rounded-lg bg-emerald-600 text-white">
                              <Play size={12} /> Execute
                            </button>
                          )}
                          {canRetry && (
                            <button onClick={() => setConfirmOp({ id: d.id, op: "retry" })} className="flex items-center gap-1 text-xs font-medium px-2.5 py-1.5 rounded-lg border border-amber-300 text-amber-700 dark:text-amber-300">
                              <RotateCcw size={12} /> Retry
                            </button>
                          )}
                          {canComp && (
                            <button onClick={() => setConfirmOp({ id: d.id, op: "compensate" })} className="flex items-center gap-1 text-xs font-medium px-2.5 py-1.5 rounded-lg border border-purple-300 text-purple-700 dark:text-purple-300">
                              <Undo2 size={12} /> Compensate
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

                  {(d.executions || []).length > 0 && (
                    <div className="border-t border-slate-100 dark:border-slate-800 pt-3 space-y-1.5">
                      <h4 className="text-xs font-semibold text-slate-700 dark:text-slate-200">Attempt &amp; Verification History</h4>
                      {d.executions.map((ex) => (
                        <div key={ex.id} className="text-[11px] rounded-lg bg-slate-50 dark:bg-slate-900/60 p-2 space-y-0.5">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium capitalize">{ex.executor_type} #{ex.attempt_number}</span>
                            <StatusBadge label={ex.execution_status} tone={ex.execution_status === "succeeded" || ex.execution_status === "compensated" ? "success" : "danger"} />
                          </div>
                          <p className="text-slate-400">{ex.duration_ms}ms · {ex.worker_id}</p>
                          {ex.verification_result?.verified != null && (
                            <p className={ex.verification_result.verified ? "text-emerald-600 dark:text-emerald-400" : "text-rose-500"}>
                              Verified: {String(ex.verification_result.verified)}
                            </p>
                          )}
                          {ex.error_details && <p className="text-rose-500">{ex.error_details}</p>}
                        </div>
                      ))}
                    </div>
                  )}

                  {(d.logs || []).length > 0 && (
                    <div className="border-t border-slate-100 dark:border-slate-800 pt-3 space-y-1 max-h-48 overflow-y-auto">
                      <h4 className="text-xs font-semibold text-slate-700 dark:text-slate-200">Execution Logs</h4>
                      {d.logs.map((lg) => (
                        <div key={lg.id} className="text-[11px] text-slate-500 dark:text-slate-400">
                          <span className="font-mono text-blue-600 dark:text-blue-400">{lg.event_name}</span>: {lg.message}
                        </div>
                      ))}
                    </div>
                  )}
                </>
              );
            })()}
          </GlassCard>
        </div>
      )}

      {tab === "po_drafts" && (
        <GlassCard className="p-5 space-y-3">
          <div>
            <h2 className="font-semibold text-slate-900 dark:text-white">Internal Purchase Order Drafts</h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">Approved internal drafts only — external supplier dispatch is honestly marked <code>not_connected</code> (no money movement).</p>
          </div>
          {poQ.isLoading ? <CardSkeleton /> : (poQ.data || []).length === 0 ? (
            <EmptyState title="No PO drafts created yet" />
          ) : (poQ.data || []).map((p) => (
            <div key={p.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 dark:border-slate-800 p-3.5 text-xs">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono font-semibold text-slate-900 dark:text-white">{p.po_number}</span>
                  <StatusBadge label={p.status.replace(/_/g, " ")} tone={p.status === "cancelled" ? "warning" : "success"} />
                  <StatusBadge label={`supplier: ${p.external_submission_status}`} tone="warning" />
                </div>
                <p className="text-slate-500 dark:text-slate-400 mt-1">
                  outlet #{p.outlet_id} · {p.currency} {Number(p.total_cost).toLocaleString("en-IN")} · {p.items.length} item(s)
                </p>
              </div>
              {p.action_record_id && (
                <button
                  onClick={() => { setTab("actions"); selectAction(p.action_record_id); }}
                  className="text-xs px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
                >
                  Open Action #{p.action_record_id}
                </button>
              )}
            </div>
          ))}
        </GlassCard>
      )}

      {tab === "registry" && (
        <GlassCard className="p-5 grid grid-cols-1 md:grid-cols-2 gap-3">
          {registryQ.isLoading ? <CardSkeleton /> : (registryQ.data || []).map((spec) => (
            <div key={spec.action_type} className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 text-xs space-y-1.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono font-semibold text-slate-900 dark:text-white">{spec.action_type}</span>
                <StatusBadge label={`risk: ${spec.risk_class}`} tone={RISK_TONE[spec.risk_class] || "info"} />
              </div>
              <p className="text-slate-500 dark:text-slate-400">{spec.description}</p>
              <p className="text-[11px] text-slate-400">
                approval: {spec.requires_approval ? "required" : "low-risk policy"} · reversible: {spec.reversible ? "yes" : "no"} · retries: {spec.max_retries} · timeout: {spec.timeout_seconds}s
              </p>
              <p className="text-[11px] text-slate-400">roles: {spec.allowed_roles.join(", ")}</p>
            </div>
          ))}
        </GlassCard>
      )}
    </div>
  );
}
