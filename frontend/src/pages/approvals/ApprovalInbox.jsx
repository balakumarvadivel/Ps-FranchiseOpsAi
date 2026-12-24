import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2, XCircle, ShieldAlert, Clock3, FileText, Settings2, RefreshCw, ExternalLink, ScrollText,
} from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, ErrorState, EmptyState } from "../../components/common/States";
import { approvalService } from "../../services/approvalService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { priorityTone } from "../../utils/formatters";

const STATUS_TONE = {
  draft: "info",
  pending: "warning",
  partially_approved: "info",
  approved: "success",
  rejected: "danger",
  escalated: "danger",
  expired: "warning",
  cancelled: "warning",
};

const TABS = [
  { key: "inbox", label: "My Approval Inbox", icon: ShieldAlert },
  { key: "all", label: "All Requests", icon: FileText },
  { key: "policies", label: "Approval Policies", icon: Settings2 },
];

function apiErrorMessage(err, fallback) {
  return err?.response?.data?.message || err?.response?.data?.detail || err?.message || fallback;
}

export default function ApprovalInbox() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const queryClient = useQueryClient();
  const toast = useToast();
  const [searchParams, setSearchParams] = useSearchParams();

  const initialId = searchParams.get("id") ? Number(searchParams.get("id")) : null;
  const [tab, setTab] = useState(initialId ? "all" : "inbox");
  const [selectedId, setSelectedId] = useState(initialId);
  const [comments, setComments] = useState("");
  const [confirmAction, setConfirmAction] = useState(null); // { id, action, version }

  useEffect(() => {
    const idParam = searchParams.get("id");
    if (idParam && Number(idParam) !== selectedId) {
      setSelectedId(Number(idParam));
      setTab("all");
    }
  }, [searchParams, selectedId]);

  const inboxQ = useQuery({ queryKey: ["approvals", "inbox"], queryFn: approvalService.inbox });
  const allQ = useQuery({ queryKey: ["approvals", "all"], queryFn: () => approvalService.list() });
  const policiesQ = useQuery({ queryKey: ["approvals", "policies"], queryFn: () => approvalService.policies() });
  const detailQ = useQuery({
    queryKey: ["approvals", "detail", selectedId],
    queryFn: () => approvalService.detail(selectedId),
    enabled: Boolean(selectedId),
  });

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ["approvals"] });
    queryClient.invalidateQueries({ queryKey: ["workflows"] });
    queryClient.invalidateQueries({ queryKey: ["actions"] });
    queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
  };

  const approveMut = useMutation({
    mutationFn: ({ id, comments: c, version }) => approvalService.approve(id, { comments: c, expected_version: version }),
    onSuccess: (data) => {
      refreshAll();
      setConfirmAction(null);
      setComments("");
      toast.success(`Request ${data.request_number}: ${data.status.replace(/_/g, " ")}.`);
    },
    onError: (err) => toast.error(apiErrorMessage(err, "Approval failed.")),
  });

  const rejectMut = useMutation({
    mutationFn: ({ id, comments: c, version }) => approvalService.reject(id, { comments: c, expected_version: version }),
    onSuccess: (data) => {
      refreshAll();
      setConfirmAction(null);
      setComments("");
      toast.success(`Request ${data.request_number} rejected.`);
    },
    onError: (err) => toast.error(apiErrorMessage(err, "Rejection failed.")),
  });

  const togglePolicyMut = useMutation({
    mutationFn: ({ id, is_active }) => approvalService.updatePolicy(id, { is_active }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["approvals", "policies"] });
      toast.success("Policy status updated.");
    },
    onError: (err) => toast.error(apiErrorMessage(err, "Could not update policy.")),
  });

  const selectRequest = (id) => {
    setSelectedId(id);
    setConfirmAction(null);
    setComments("");
    const sp = new URLSearchParams(searchParams);
    sp.set("id", String(id));
    setSearchParams(sp, { replace: true });
  };

  const rows = tab === "inbox" ? (inboxQ.data || []) : (allQ.data || []);
  const activeQuery = tab === "inbox" ? inboxQ : allQ;

  const handleConfirm = () => {
    if (!confirmAction) return;
    if (confirmAction.action === "reject" && !comments.trim()) {
      toast.error("Please provide a reason before rejecting.");
      return;
    }
    const payload = { id: confirmAction.id, comments: comments.trim(), version: confirmAction.version };
    if (confirmAction.action === "approve") approveMut.mutate(payload);
    else rejectMut.mutate(payload);
  };

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="GOVERNANCE · HUMAN-IN-THE-LOOP"
        title="Approval Inbox"
        subtitle="Review, approve, or reject proposed franchise actions with sequential multi-level authorization and immutable audit history."
        actions={
          <button
            onClick={refreshAll}
            aria-label="Refresh approvals"
            className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-medium border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
          >
            <RefreshCw size={14} /> Refresh
          </button>
        }
      />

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
            {t.key === "inbox" && (inboxQ.data?.length || 0) > 0 && (
              <span className="ml-1 px-1.5 py-0.5 text-[10px] rounded-full bg-rose-500 text-white">{inboxQ.data.length}</span>
            )}
          </button>
        ))}
      </div>

      {tab !== "policies" ? (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
          <GlassCard className="p-4 lg:col-span-2 space-y-2.5">
            {activeQuery.isLoading ? <CardSkeleton /> : activeQuery.isError ? (
              <ErrorState message="Couldn't load approval requests." onRetry={activeQuery.refetch} />
            ) : rows.length === 0 ? (
              <EmptyState
                title={tab === "inbox" ? "No pending approvals for your role" : "No approval requests yet"}
                subtitle={tab === "inbox" ? "Requests awaiting your authorization appear here automatically via live updates." : "Submitted requests and workflow checkpoints will appear here."}
              />
            ) : rows.map((r) => (
              <button
                key={r.id}
                onClick={() => selectRequest(r.id)}
                className={`w-full text-left rounded-xl border p-3.5 transition-all ${
                  selectedId === r.id
                    ? "border-blue-400 bg-blue-50/40 dark:bg-blue-500/10"
                    : "border-slate-200 dark:border-slate-800 hover:bg-slate-50/70 dark:hover:bg-slate-900/50"
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-[11px] text-slate-400">{r.request_number}</span>
                    <StatusBadge
                      label={r.status === "partially_approved" ? "partially approved (awaiting next level)" : r.status.replace(/_/g, " ")}
                      tone={STATUS_TONE[r.status] || "info"}
                    />
                    <StatusBadge label={r.severity} tone={priorityTone[r.severity] || "info"} />
                  </div>
                  <span className="text-[11px] text-slate-400">
                    Level {r.current_approval_level}/{r.required_approval_levels}
                  </span>
                </div>
                <p className="font-medium text-sm text-slate-900 dark:text-white mt-1">{r.title}</p>
                <div className="flex flex-wrap items-center gap-3 mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                  <span className="font-mono">{r.request_type}</span>
                  {r.outlet_id != null && <span>outlet #{r.outlet_id}</span>}
                  {r.estimated_cost != null && <span>{r.currency} {Number(r.estimated_cost).toLocaleString("en-IN")}</span>}
                  {r.due_at && <span className="flex items-center gap-1"><Clock3 size={11} /> SLA {new Date(r.due_at).toLocaleDateString("en-IN")}</span>}
                </div>
              </button>
            ))}
          </GlassCard>

          <GlassCard className="p-4 space-y-4">
            {!selectedId ? (
              <EmptyState title="Select a request" subtitle="Inspect policy snapshot, decision history, and linked workflow or action records." />
            ) : detailQ.isLoading ? <CardSkeleton /> : detailQ.isError ? (
              <ErrorState message="Couldn't load details." onRetry={detailQ.refetch} />
            ) : (() => {
              const d = detailQ.data;
              const linkedActionId = d.payload_snapshot?.action_record_id;
              const isActionableState = ["pending", "partially_approved", "escalated"].includes(d.status);
              const requiredRoles = d.policy_snapshot?.approver_roles || [];
              const currentRoleNeeded = requiredRoles[d.current_approval_level - 1];

              return (
                <>
                  <div>
                    <div className="flex flex-wrap items-center gap-2 mb-1">
                      <span className="font-mono text-[11px] text-slate-400">{d.request_number}</span>
                      <StatusBadge label={d.status.replace(/_/g, " ")} tone={STATUS_TONE[d.status] || "info"} />
                    </div>
                    <h3 className="font-semibold text-slate-900 dark:text-white">{d.title}</h3>
                    {d.description && <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{d.description}</p>}
                  </div>

                  <div className="rounded-xl bg-slate-50 dark:bg-slate-900/60 p-3 text-xs space-y-1">
                    <p><span className="text-slate-400">Progress:</span> Level {d.current_approval_level} of {d.required_approval_levels}{isActionableState && currentRoleNeeded ? ` (needs ${currentRoleNeeded})` : ""}</p>
                    <p><span className="text-slate-400">Risk class:</span> {d.risk_class}</p>
                    <p><span className="text-slate-400">Outlet:</span> {d.outlet_id != null ? `#${d.outlet_id}` : "Network-wide"}</p>
                    {d.requested_by != null && <p><span className="text-slate-400">Requester:</span> user #{d.requested_by}</p>}
                    {d.estimated_cost != null && <p><span className="text-slate-400">Amount:</span> {d.currency} {Number(d.estimated_cost).toLocaleString("en-IN")}</p>}
                    {d.policy_snapshot?.name && <p><span className="text-slate-400">Policy:</span> {d.policy_snapshot.name} (v{d.policy_snapshot.version})</p>}
                    {requiredRoles.length > 0 && <p><span className="text-slate-400">Chain:</span> {requiredRoles.join(" → ")}</p>}
                    {d.due_at && <p><span className="text-slate-400">SLA due:</span> {new Date(d.due_at).toLocaleString("en-IN")}</p>}
                    {d.expires_at && <p><span className="text-slate-400">Expires:</span> {new Date(d.expires_at).toLocaleString("en-IN")}</p>}
                  </div>

                  {/* Cross-entity Links */}
                  <div className="flex flex-wrap gap-1.5 text-[11px]">
                    {linkedActionId && (
                      <Link to={`/app/actions?id=${linkedActionId}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-blue-200 dark:border-blue-500/30 text-blue-700 dark:text-blue-300 hover:bg-blue-50 dark:hover:bg-blue-500/10">
                        <ExternalLink size={11} /> Action #{linkedActionId}
                      </Link>
                    )}
                    {d.workflow_instance_id && (
                      <Link to={`/app/workflows?id=${d.workflow_instance_id}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800">
                        <ExternalLink size={11} /> Workflow #{d.workflow_instance_id}
                      </Link>
                    )}
                    {d.recommendation_id && (
                      <Link to={`/app/recommendations?id=${d.recommendation_id}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800">
                        <ExternalLink size={11} /> Rec #{d.recommendation_id}
                      </Link>
                    )}
                    {d.correlation_id && (
                      <Link to={`/app/audit-trail?correlation_id=${encodeURIComponent(d.correlation_id)}`} className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800">
                        <ScrollText size={11} /> Audit Trail
                      </Link>
                    )}
                  </div>

                  {isActionableState ? (
                    d.can_decide ? (
                      <div className="space-y-2 border-t border-slate-100 dark:border-slate-800 pt-3">
                        <textarea
                          rows={2}
                          value={comments}
                          onChange={(e) => setComments(e.target.value)}
                          placeholder="Comments (required for rejection)"
                          className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
                        />
                        {confirmAction?.id === d.id ? (
                          <div className="flex items-center gap-2">
                            <button
                              onClick={handleConfirm}
                              disabled={approveMut.isPending || rejectMut.isPending}
                              className={`flex-1 text-xs font-medium px-3 py-1.5 rounded-lg text-white ${confirmAction.action === "approve" ? "bg-emerald-600" : "bg-rose-600"}`}
                            >
                              Confirm {confirmAction.action}
                            </button>
                            <button onClick={() => setConfirmAction(null)} className="text-xs px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700">
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <div className="flex items-center gap-2">
                            <button
                              onClick={() => setConfirmAction({ id: d.id, action: "approve", version: d.version })}
                              className="flex-1 flex items-center justify-center gap-1 text-xs font-medium px-3 py-1.5 rounded-lg text-white bg-emerald-600 hover:bg-emerald-700"
                            >
                              <CheckCircle2 size={13} /> Approve
                            </button>
                            <button
                              onClick={() => setConfirmAction({ id: d.id, action: "reject", version: d.version })}
                              className="flex-1 flex items-center justify-center gap-1 text-xs font-medium px-3 py-1.5 rounded-lg border border-rose-200 dark:border-rose-500/30 text-rose-600"
                            >
                              <XCircle size={13} /> Reject
                            </button>
                          </div>
                        )}
                      </div>
                    ) : (
                      <p className="text-xs text-amber-600 dark:text-amber-400 border-t border-slate-100 dark:border-slate-800 pt-3">
                        {d.cannot_decide_reason}
                      </p>
                    )
                  ) : (
                    <p className="text-xs text-slate-400 border-t border-slate-100 dark:border-slate-800 pt-3">
                      This request is in terminal state <strong>{d.status}</strong> and cannot be modified.
                    </p>
                  )}

                  {(d.decisions || []).length > 0 && (
                    <div className="border-t border-slate-100 dark:border-slate-800 pt-3 space-y-1.5">
                      <h4 className="text-xs font-semibold text-slate-700 dark:text-slate-200">Decision History</h4>
                      {d.decisions.map((dec) => (
                        <div key={dec.id} className="text-[11px] rounded-lg bg-slate-50 dark:bg-slate-900/60 p-2">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium capitalize">{dec.decision} · Level {dec.approval_level}</span>
                            <span className="text-slate-400">user #{dec.decided_by}</span>
                          </div>
                          {dec.comments && <p className="text-slate-500 dark:text-slate-400 mt-0.5">{dec.comments}</p>}
                          {dec.decided_at && <p className="text-[10px] text-slate-400 mt-0.5">{new Date(dec.decided_at).toLocaleString("en-IN")}</p>}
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
          <h2 className="font-semibold text-slate-900 dark:text-white">Configured Approval Policies</h2>
          {policiesQ.isLoading ? <CardSkeleton /> : (policiesQ.data || []).map((p) => (
            <div key={p.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 dark:border-slate-800 p-3.5 text-xs">
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-slate-900 dark:text-white">{p.name}</span>
                  <StatusBadge label={p.is_active ? "active" : "inactive"} tone={p.is_active ? "success" : "warning"} />
                  <span className="text-slate-400">v{p.version}</span>
                </div>
                <p className="text-slate-500 dark:text-slate-400 mt-1">
                  type: <span className="font-mono">{p.request_type}</span> · levels: {p.required_approval_levels} ({p.approver_roles.join(" → ")}) · SLA: {p.sla_hours}h · Expire: {p.escalation_after_hours}h
                </p>
              </div>
              {isAdmin && (
                <button
                  onClick={() => togglePolicyMut.mutate({ id: p.id, is_active: !p.is_active })}
                  className="px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
                >
                  {p.is_active ? "Disable" : "Enable"}
                </button>
              )}
            </div>
          ))}
        </GlassCard>
      )}
    </div>
  );
}
