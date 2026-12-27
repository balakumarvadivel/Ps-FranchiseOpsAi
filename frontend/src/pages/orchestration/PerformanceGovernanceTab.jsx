import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Scale,
  XCircle,
} from "lucide-react";

import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, EmptyState } from "../../components/common/States";
import { orchestrationService } from "../../services/orchestrationService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";

const lcTone = {
  ACTIVE: "success",
  MONITORED: "warning",
  RESTRICTED: "warning",
  SUSPENDED: "danger",
  RETIRED: "danger",
  PENDING_APPROVAL: "info",
  APPROVED: "success",
  REJECTED: "danger",
  SUFFICIENT: "success",
  INSUFFICIENT_DATA: "warning",
  COMPLETED: "success",
};

export default function PerformanceGovernanceTab() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const toast = useToast();
  const isAdmin = user?.role === "admin";
  const canRequest = ["admin", "regional_manager"].includes(user?.role);

  const [windowDays, setWindowDays] = useState(30);
  const [reqAgent, setReqAgent] = useState("inventory");
  const [reqStatus, setReqStatus] = useState("MONITORED");
  const [reason, setReason] = useState("");
  const [decisionReason, setDecisionReason] = useState("");
  const [formErr, setFormErr] = useState("");

  const ovQ = useQuery({ queryKey: ["orchestration", "governance", "overview"], queryFn: () => orchestrationService.governanceOverview() });
  const evalQ = useQuery({ queryKey: ["orchestration", "governance", "evaluations"], queryFn: () => orchestrationService.governanceEvaluations() });
  const reqQ = useQuery({ queryKey: ["orchestration", "governance", "requests"], queryFn: () => orchestrationService.governanceRequests() });
  const auditQ = useQuery({ queryKey: ["orchestration", "governance", "audit"], queryFn: () => orchestrationService.governanceAudit() });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["orchestration", "governance"] });

  const evalMut = useMutation({
    mutationFn: () => orchestrationService.runGovernanceEvaluation({ scope_type: "system", window_days: Number(windowDays) }),
    onSuccess: (d) => { setFormErr(""); invalidate(); toast?.success?.(`System evaluation: ${d.evaluation.status}`); },
    onError: (e) => setFormErr(e?.response?.data?.detail || e?.response?.data?.message || "Evaluation failed."),
  });

  const reqMut = useMutation({
    mutationFn: () => orchestrationService.createGovernanceRequest({
      agent_key: reqAgent,
      requested_status: reqStatus,
      reason: reason.trim(),
    }),
    onSuccess: () => { setFormErr(""); setReason(""); invalidate(); toast?.success?.("Governance change request submitted."); },
    onError: (e) => setFormErr(e?.response?.data?.detail || e?.response?.data?.message || "Request rejected."),
  });

  const approveMut = useMutation({
    mutationFn: (uid) => orchestrationService.approveGovernanceRequest(uid, (decisionReason || "Approved by admin.").trim()),
    onSuccess: () => { setFormErr(""); setDecisionReason(""); invalidate(); toast?.success?.("Governance request approved."); },
    onError: (e) => setFormErr(e?.response?.data?.detail || e?.response?.data?.message || "Approval blocked."),
  });

  const rejectMut = useMutation({
    mutationFn: (uid) => orchestrationService.rejectGovernanceRequest(uid, (decisionReason || "Rejected by admin.").trim()),
    onSuccess: () => { setFormErr(""); setDecisionReason(""); invalidate(); toast?.success?.("Governance request rejected."); },
    onError: (e) => setFormErr(e?.response?.data?.detail || e?.response?.data?.message || "Rejection failed."),
  });

  const ov = ovQ.data || {};
  const agents = ov.agents || [];
  const evalRuns = evalQ.data?.items || [];
  const requests = reqQ.data?.items || [];
  const auditItems = auditQ.data?.items || [];

  return (
    <div className="space-y-6">
      {formErr && (
        <div className="rounded-lg border border-rose-300 bg-rose-50 dark:bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-200 flex items-center gap-2">
          <AlertTriangle size={14} /> {formErr}
        </div>
      )}

      {/* KPIs */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Registered Agents</p>
          <p className="text-2xl font-bold mt-1">{ov.total_agents ?? 0}</p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">With Sufficient Data</p>
          <p className="text-2xl font-bold mt-1 text-emerald-600">{ov.evaluated_with_data ?? 0}</p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Evaluation Runs</p>
          <p className="text-2xl font-bold mt-1 text-blue-600">{ov.total_evaluation_runs ?? 0}</p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Pending Approvals</p>
          <p className="text-2xl font-bold mt-1 text-amber-600">{ov.pending_governance_requests ?? 0}</p>
        </GlassCard>
      </div>

      {/* Run System Evaluation */}
      <GlassCard className="p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-semibold text-slate-900 dark:text-white flex items-center gap-2">
            <Activity size={16} className="text-blue-500" /> Agent Performance Overview &amp; Evaluation Center
          </h2>
          <div className="flex items-center gap-2">
            <select value={windowDays} onChange={(e) => setWindowDays(e.target.value)} className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5">
              <option value={7}>7 days</option>
              <option value={30}>30 days</option>
              <option value={90}>90 days</option>
            </select>
            <button onClick={() => evalMut.mutate()} disabled={evalMut.isPending} className="px-3 py-1.5 rounded-lg text-xs font-medium text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-60">
              Run System Evaluation
            </button>
          </div>
        </div>

        {ovQ.isLoading ? <CardSkeleton /> : (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 text-xs">
            {agents.map((a) => (
              <div key={a.agent_key} className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-semibold">{a.agent_key}</span>
                  <StatusBadge label={a.lifecycle_status} tone={lcTone[a.lifecycle_status] || "info"} />
                </div>
                <p className="text-[11px] text-slate-500">{a.name}</p>
                <div className="flex items-center justify-between pt-1">
                  <span className="font-semibold">
                    {a.latest_overall_score !== null && a.latest_overall_score !== undefined
                      ? `Score: ${a.latest_overall_score}`
                      : "INSUFFICIENT_DATA"}
                  </span>
                  <StatusBadge label={a.latest_evidence_status} tone={lcTone[a.latest_evidence_status] || "warning"} />
                </div>
              </div>
            ))}
          </div>
        )}
      </GlassCard>

      {/* Governance Lifecycle & Approval Requests */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <GlassCard className="p-5 space-y-3">
          <h3 className="font-semibold text-slate-900 dark:text-white flex items-center gap-2">
            <Scale size={15} className="text-amber-500" /> Governance Requests ({requests.length})
          </h3>
          {canRequest && (
            <div className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 space-y-2 text-xs">
              <div className="flex flex-wrap gap-2">
                <select value={reqAgent} onChange={(e) => setReqAgent(e.target.value)} className="rounded border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1">
                  {agents.map((a) => <option key={a.agent_key} value={a.agent_key}>{a.agent_key}</option>)}
                </select>
                <select value={reqStatus} onChange={(e) => setReqStatus(e.target.value)} className="rounded border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1">
                  {["ACTIVE", "MONITORED", "RESTRICTED", "SUSPENDED", "RETIRED"].map((s) => <option key={s} value={s}>{s}</option>)}
                </select>
              </div>
              <input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Evidence-backed reason (min 5 chars)..." className="w-full rounded border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5" />
              <button onClick={() => reqMut.mutate()} disabled={reqMut.isPending || reason.trim().length < 5} className="px-3 py-1 rounded bg-amber-600 text-white disabled:opacity-60">
                Request Transition
              </button>
            </div>
          )}

          {isAdmin && (
            <input value={decisionReason} onChange={(e) => setDecisionReason(e.target.value)} placeholder="Approval/rejection reason..." className="w-full text-xs rounded border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5" />
          )}

          {requests.length === 0 ? <EmptyState title="No governance requests" /> : (
            <div className="space-y-2 max-h-72 overflow-y-auto text-xs">
              {requests.map((r) => (
                <div key={r.request_uid} className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 space-y-1">
                  <div className="flex justify-between gap-2">
                    <span className="font-mono font-semibold">{r.agent_key}: {r.current_status} → {r.requested_status}</span>
                    <StatusBadge label={r.status} tone={lcTone[r.status] || "info"} />
                  </div>
                  <p className="text-slate-500">{r.reason} · by {r.requested_by_email}</p>
                  {isAdmin && r.status === "PENDING_APPROVAL" && (
                    <div className="flex gap-2 pt-1">
                      <button onClick={() => approveMut.mutate(r.request_uid)} className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-emerald-600 text-white text-[11px]">
                        <CheckCircle2 size={11} /> Approve
                      </button>
                      <button onClick={() => rejectMut.mutate(r.request_uid)} className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-rose-300 text-rose-600 text-[11px]">
                        <XCircle size={11} /> Reject
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </GlassCard>

        <GlassCard className="p-5 space-y-3">
          <h3 className="font-semibold text-slate-900 dark:text-white">Evaluation History ({evalRuns.length})</h3>
          {evalRuns.length === 0 ? <EmptyState title="No evaluation runs yet" /> : (
            <div className="space-y-2 max-h-60 overflow-y-auto text-xs">
              {evalRuns.map((er) => (
                <div key={er.eval_run_uid} className="rounded-lg border border-slate-200 dark:border-slate-800 p-2.5 flex justify-between gap-2">
                  <div>
                    <span className="font-mono font-semibold">{er.scope_type} ({er.window_days}d)</span>
                    <p className="text-[11px] text-slate-500">Sufficient: {er.summary?.agents_sufficient_data ?? 0}/{er.summary?.agents_evaluated ?? 0} · Degraded: {er.degradation_count}</p>
                  </div>
                  <StatusBadge label={er.status} tone={lcTone[er.status] || "warning"} />
                </div>
              ))}
            </div>
          )}

          <h3 className="font-semibold text-slate-900 dark:text-white pt-2">Governance Audit Timeline ({auditItems.length})</h3>
          {auditItems.length === 0 ? <EmptyState title="No governance audit events yet" /> : (
            <div className="space-y-1.5 max-h-56 overflow-y-auto text-xs">
              {auditItems.map((a) => (
                <div key={a.event_uid} className="border-b border-slate-100 dark:border-slate-800 pb-1.5">
                  <span className="font-mono font-medium">{a.event_type}</span> · {a.agent_key}
                  <p className="text-[11px] text-slate-400">{a.actor_email} · {a.from_state || "INIT"} → {a.to_state}</p>
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      </div>
    </div>
  );
}
