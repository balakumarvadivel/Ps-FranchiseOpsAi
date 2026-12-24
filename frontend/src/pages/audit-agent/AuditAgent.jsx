import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  RefreshCw, ShieldCheck, ShieldAlert, ClipboardList, AlertTriangle,
  Plus, CheckCircle2, CalendarClock,
} from "lucide-react";
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from "recharts";

import { PageHeader } from "../../components/common/PageHeader";
import { KPICard } from "../../components/common/KPICard";
import { GlassCard } from "../../components/common/GlassCard";
import { DataTable } from "../../components/common/DataTable";
import { StatusBadge } from "../../components/common/StatusBadge";
import { ChartTooltip } from "../../components/charts/ChartTooltip";
import { CardSkeleton, ErrorState, EmptyState } from "../../components/common/States";

import { auditService } from "../../services/staffMarketingAuditService";
import { outletService } from "../../services/outletService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";

const severityTone = { critical: "danger", high: "warning", medium: "info", low: "success" };
const APPROVAL_STAGE_LABELS = {
  auditor_review: "Auditor Review",
  supervisor_review: "Supervisor Review",
  manager_approval: "Manager Approval",
  final_approval: "Final Approval",
};
const evidenceStatusTone = { pending: "warning", verified: "success", rejected: "danger" };
const approvalStatusTone = { pending: "info", approved: "success", rejected: "danger", changes_requested: "warning" };

function ScheduleAuditForm({ outlets }) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [form, setForm] = useState({ outlet_id: "", scheduled_date: "", auditor_name: "" });

  const scheduleMutation = useMutation({
    mutationFn: () => auditService.schedule({ ...form, outlet_id: Number(form.outlet_id) }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["audits"] });
      toast.success("Audit scheduled with 4-stage approval workflow.");
      setForm({ outlet_id: "", scheduled_date: "", auditor_name: "" });
    },
  });

  return (
    <GlassCard className="p-5">
      <h2 className="font-semibold text-slate-900 dark:text-white mb-4">Schedule an Audit</h2>
      <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-3">
        <select value={form.outlet_id} onChange={(e) => setForm({ ...form, outlet_id: e.target.value })}
          className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2">
          <option value="">Select outlet...</option>
          {outlets.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select>
        <input type="date" value={form.scheduled_date} onChange={(e) => setForm({ ...form, scheduled_date: e.target.value })}
          className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2" />
        <input placeholder="Auditor name" value={form.auditor_name} onChange={(e) => setForm({ ...form, auditor_name: e.target.value })}
          className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2" />
        <button onClick={() => scheduleMutation.mutate()} disabled={!form.outlet_id || !form.scheduled_date || scheduleMutation.isPending}
          className="flex items-center justify-center gap-1 text-xs font-medium py-2 rounded-lg text-white bg-gradient-to-r from-blue-600 to-purple-600 disabled:opacity-50">
          <Plus size={12} /> {scheduleMutation.isPending ? "Scheduling..." : "Schedule"}
        </button>
      </div>
      {scheduleMutation.isError && <p className="text-xs text-rose-500 mt-2">{scheduleMutation.error?.response?.data?.message || "Couldn't schedule audit."}</p>}
    </GlassCard>
  );
}

function AuditWorkspacePanel({ audits, outletNameById, canManage }) {
  const queryClient = useQueryClient();
  const [auditId, setAuditId] = useState("");
  const [findingForm, setFindingForm] = useState({ category: "hygiene", finding: "", severity: "low", is_violation: false });
  const [evidenceForm, setEvidenceForm] = useState({ evidence_type: "document", description: "", submitted_date: "", expiry_date: "" });
  const [completeScore, setCompleteScore] = useState("85");

  const selectedAudit = audits.find((a) => String(a.id) === String(auditId));

  const reportsQ = useQuery({
    queryKey: ["audits", "reports", auditId],
    queryFn: () => auditService.reportsFor(auditId),
    enabled: !!auditId,
  });
  const evidenceQ = useQuery({
    queryKey: ["audits", "evidence", auditId],
    queryFn: () => auditService.evidenceFor(auditId),
    enabled: !!auditId,
  });
  const approvalsQ = useQuery({
    queryKey: ["audits", "approvals", auditId],
    queryFn: () => auditService.approvalsFor(auditId),
    enabled: !!auditId,
  });

  const addFindingMutation = useMutation({
    mutationFn: () => auditService.addFinding({ ...findingForm, audit_id: Number(auditId) }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["audits", "reports", auditId] });
      setFindingForm({ category: "hygiene", finding: "", severity: "low", is_violation: false });
    },
  });

  const resolveMutation = useMutation({
    mutationFn: (reportId) => auditService.resolveFinding(reportId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["audits", "reports", auditId] }),
  });

  const submitEvidenceMutation = useMutation({
    mutationFn: () => auditService.submitEvidence({ ...evidenceForm, audit_id: Number(auditId), expiry_date: evidenceForm.expiry_date || null }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["audits", "evidence", auditId] });
      queryClient.invalidateQueries({ queryKey: ["audits", "expiring-evidence"] });
      setEvidenceForm({ evidence_type: "document", description: "", submitted_date: "", expiry_date: "" });
    },
  });

  const verifyEvidenceMutation = useMutation({
    mutationFn: ({ id, status }) => auditService.verifyEvidence(id, { verification_status: status, verification_score: status === "verified" ? 95 : 20 }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["audits", "evidence", auditId] }),
  });

  const decideMutation = useMutation({
    mutationFn: ({ approvalId, status }) => auditService.decideApproval(approvalId, { status }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["audits"] }),
  });

  const completeMutation = useMutation({
    mutationFn: () => auditService.complete(Number(auditId), {
      completed_date: new Date().toISOString().slice(0, 10),
      compliance_score: Number(completeScore),
    }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["audits"] }),
  });

  return (
    <GlassCard className="p-5 space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h2 className="font-semibold text-slate-900 dark:text-white">Audit Workspace — Findings, Evidence &amp; Approvals</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400">Select an audit once to manage findings, evidence verification, and 4-stage approvals</p>
        </div>
        <select value={auditId} onChange={(e) => setAuditId(e.target.value)}
          className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 min-w-[240px]">
          <option value="">Select an audit...</option>
          {audits.map((a) => (
            <option key={a.id} value={a.id}>
              #{a.id} · {outletNameById[a.outlet_id] || `Outlet ${a.outlet_id}`} · {a.scheduled_date} ({a.status})
            </option>
          ))}
        </select>
      </div>

      {!auditId ? (
        <EmptyState title="Choose an audit above" subtitle="Findings, evidence, and approval stages will load here." />
      ) : (
        <div className="space-y-5">
          {canManage && selectedAudit && selectedAudit.status !== "completed" && (
            <div className="flex flex-wrap items-center gap-3 rounded-xl border border-blue-200 dark:border-blue-500/30 bg-blue-50/50 dark:bg-blue-500/10 p-3">
              <span className="text-xs font-medium text-blue-800 dark:text-blue-300">Complete this audit:</span>
              <input type="number" min={0} max={100} value={completeScore} onChange={(e) => setCompleteScore(e.target.value)}
                className="w-24 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5" />
              <span className="text-[11px] text-slate-500 dark:text-slate-400">Compliance score (0-100)</span>
              <button onClick={() => completeMutation.mutate()} disabled={completeMutation.isPending}
                className="ml-auto text-xs font-medium px-3 py-1.5 rounded-lg text-white bg-gradient-to-r from-blue-600 to-purple-600 disabled:opacity-50">
                {completeMutation.isPending ? "Completing..." : "Mark Completed"}
              </button>
            </div>
          )}

          <div>
            <p className="text-xs font-medium text-slate-500 dark:text-slate-400 mb-2">Findings</p>
            {canManage && (
              <div className="grid grid-cols-2 md:grid-cols-6 gap-2 mb-3 p-3 rounded-xl border border-slate-200 dark:border-slate-800">
                <select value={findingForm.category} onChange={(e) => setFindingForm({ ...findingForm, category: e.target.value })}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1.5">
                  <option value="hygiene">Hygiene</option>
                  <option value="financial">Financial</option>
                  <option value="safety">Safety</option>
                  <option value="inventory">Inventory</option>
                </select>
                <select value={findingForm.severity} onChange={(e) => setFindingForm({ ...findingForm, severity: e.target.value })}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1.5">
                  <option value="low">Low</option>
                  <option value="medium">Medium</option>
                  <option value="high">High</option>
                  <option value="critical">Critical</option>
                </select>
                <input placeholder="Finding description" value={findingForm.finding} onChange={(e) => setFindingForm({ ...findingForm, finding: e.target.value })}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1.5 col-span-2" />
                <label className="flex items-center gap-1.5 text-xs text-slate-500 dark:text-slate-400">
                  <input type="checkbox" checked={findingForm.is_violation} onChange={(e) => setFindingForm({ ...findingForm, is_violation: e.target.checked })} />
                  Violation
                </label>
                <button onClick={() => addFindingMutation.mutate()} disabled={!findingForm.finding || addFindingMutation.isPending}
                  className="text-xs font-medium rounded-lg text-white bg-gradient-to-r from-blue-600 to-purple-600 disabled:opacity-50 py-1.5">
                  {addFindingMutation.isPending ? "Adding..." : "Add Finding"}
                </button>
              </div>
            )}

            {reportsQ.isLoading ? <CardSkeleton /> : reportsQ.isError ? (
              <ErrorState message="Couldn't load findings." onRetry={reportsQ.refetch} />
            ) : reportsQ.data.length === 0 ? <EmptyState title="No findings recorded for this audit yet" /> : (
              <div className="space-y-2">
                {reportsQ.data.map((f) => (
                  <div key={f.id} className={`flex items-center gap-3 rounded-xl border p-3 ${f.resolved ? "border-slate-100 dark:border-slate-800 opacity-60" : "border-slate-200 dark:border-slate-700"}`}>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <StatusBadge label={f.severity} tone={severityTone[f.severity]} />
                        <span className="text-[11px] text-slate-400 capitalize">{f.category}</span>
                        {f.is_violation && <StatusBadge label="Violation" tone="danger" />}
                        {f.resolved && <StatusBadge label="Resolved" tone="success" />}
                      </div>
                      <p className="text-sm text-slate-700 dark:text-slate-200 mt-1">{f.finding}</p>
                    </div>
                    {!f.resolved && (
                      <button onClick={() => resolveMutation.mutate(f.id)}
                        className="flex items-center gap-1 text-[11px] font-medium px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-emerald-50 hover:text-emerald-600 dark:hover:bg-emerald-500/10 shrink-0">
                        <CheckCircle2 size={12} /> Resolve
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5 pt-3 border-t border-slate-100 dark:border-slate-800">
            <div>
              <p className="text-xs font-medium text-slate-500 dark:text-slate-400 mb-2">Approval Stages</p>
              {approvalsQ.isLoading ? <CardSkeleton /> : approvalsQ.isError ? (
                <ErrorState message="Couldn't load approval workflow." onRetry={approvalsQ.refetch} />
              ) : (
                <div className="space-y-2">
                  {approvalsQ.data.map((a) => (
                    <div key={a.id} className="flex items-center gap-3 rounded-xl border border-slate-100 dark:border-slate-800 p-3">
                      <div className="flex-1 min-w-0">
                        <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{APPROVAL_STAGE_LABELS[a.stage] || a.stage}</p>
                        {a.approver_name && <p className="text-[11px] text-slate-400">{a.approver_name}</p>}
                      </div>
                      <StatusBadge label={a.status.replace("_", " ")} tone={approvalStatusTone[a.status]} />
                      {canManage && a.status === "pending" && (
                        <div className="flex gap-1 shrink-0">
                          <button onClick={() => decideMutation.mutate({ approvalId: a.id, status: "approved" })}
                            className="text-[10px] font-medium px-2 py-1 rounded-lg border border-emerald-200 dark:border-emerald-500/30 text-emerald-600 hover:bg-emerald-50 dark:hover:bg-emerald-500/10">
                            Approve
                          </button>
                          <button onClick={() => decideMutation.mutate({ approvalId: a.id, status: "rejected" })}
                            className="text-[10px] font-medium px-2 py-1 rounded-lg border border-rose-200 dark:border-rose-500/30 text-rose-600 hover:bg-rose-50 dark:hover:bg-rose-500/10">
                            Reject
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div>
              <p className="text-xs font-medium text-slate-500 dark:text-slate-400 mb-2">Evidence</p>
              <div className="grid grid-cols-2 gap-2 mb-3 p-3 rounded-xl border border-slate-200 dark:border-slate-800">
                <select value={evidenceForm.evidence_type} onChange={(e) => setEvidenceForm({ ...evidenceForm, evidence_type: e.target.value })}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1.5">
                  <option value="document">Document</option>
                  <option value="photo">Photo</option>
                  <option value="receipt">Receipt</option>
                  <option value="checklist">Checklist</option>
                  <option value="log">Log</option>
                </select>
                <input type="date" value={evidenceForm.submitted_date} onChange={(e) => setEvidenceForm({ ...evidenceForm, submitted_date: e.target.value })}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1.5" />
                <input placeholder="Description" value={evidenceForm.description} onChange={(e) => setEvidenceForm({ ...evidenceForm, description: e.target.value })}
                  className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1.5 col-span-2" />
                <button onClick={() => submitEvidenceMutation.mutate()} disabled={!evidenceForm.submitted_date || submitEvidenceMutation.isPending}
                  className="col-span-2 text-xs font-medium py-1.5 rounded-lg text-white bg-gradient-to-r from-blue-600 to-purple-600 disabled:opacity-50">
                  {submitEvidenceMutation.isPending ? "Submitting..." : "Submit Evidence"}
                </button>
              </div>

              {evidenceQ.isLoading ? <CardSkeleton /> : evidenceQ.isError ? (
                <ErrorState message="Couldn't load evidence." onRetry={evidenceQ.refetch} />
              ) : evidenceQ.data.length === 0 ? <EmptyState title="No evidence submitted yet" /> : (
                <div className="space-y-2 max-h-[280px] overflow-y-auto pr-1">
                  {evidenceQ.data.map((ev) => (
                    <div key={ev.id} className="flex items-center gap-2 rounded-xl border border-slate-100 dark:border-slate-800 p-2.5">
                      <div className="min-w-0 flex-1">
                        <p className="text-xs font-medium text-slate-800 dark:text-slate-100 capitalize">{ev.evidence_type}{ev.description ? ` — ${ev.description}` : ""}</p>
                        <p className="text-[11px] text-slate-400">Submitted {ev.submitted_date}{ev.expiry_date ? ` · Expires ${ev.expiry_date}` : ""}</p>
                      </div>
                      <StatusBadge label={ev.verification_status} tone={evidenceStatusTone[ev.verification_status]} />
                      {canManage && ev.verification_status === "pending" && (
                        <div className="flex gap-1 shrink-0">
                          <button onClick={() => verifyEvidenceMutation.mutate({ id: ev.id, status: "verified" })}
                            className="text-[10px] font-medium px-1.5 py-0.5 rounded border border-emerald-200 dark:border-emerald-500/30 text-emerald-600">
                            Verify
                          </button>
                          <button onClick={() => verifyEvidenceMutation.mutate({ id: ev.id, status: "rejected" })}
                            className="text-[10px] font-medium px-1.5 py-0.5 rounded border border-rose-200 dark:border-rose-500/30 text-rose-600">
                            Reject
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </GlassCard>
  );
}

export default function AuditAgent() {
  const { user } = useAuth();
  const canManage = ["admin", "regional_manager"].includes(user?.role);
  const queryClient = useQueryClient();

  const auditsQ = useQuery({ queryKey: ["audits", "list"], queryFn: () => auditService.list({}) });
  const pendingQ = useQuery({ queryKey: ["audits", "pending"], queryFn: auditService.pending });
  const riskQ = useQuery({ queryKey: ["audits", "risk-overview"], queryFn: auditService.riskOverview });
  const trendQ = useQuery({ queryKey: ["audits", "compliance-trend"], queryFn: auditService.complianceTrend });
  const expiringQ = useQuery({ queryKey: ["audits", "expiring-evidence"], queryFn: () => auditService.expiringEvidence(30) });
  const outletsQ = useQuery({ queryKey: ["outlets", "list"], queryFn: () => outletService.list() });

  const outlets = outletsQ.data || [];
  const outletNameById = Object.fromEntries(outlets.map((o) => [o.id, o.name]));
  const audits = auditsQ.data || [];
  const scored = audits.filter((a) => a.compliance_score != null);
  const avgCompliance = scored.length
    ? Math.round(scored.reduce((s, a) => s + Number(a.compliance_score), 0) / scored.length)
    : 0;
  const fraudFlags = (riskQ.data || []).filter((r) => r.fraud_risk_flag).length;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="AI AGENT · AUDIT"
        title="Audit Agent"
        subtitle="Track compliance scores, evidence verification, multi-stage approvals, and AI-driven risk and fraud detection."
        actions={
          <button
            onClick={() => queryClient.invalidateQueries({ queryKey: ["audits"] })}
            aria-label="Refresh audits"
            className="p-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
          >
            <RefreshCw size={15} />
          </button>
        }
      />

      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <KPICard label="Total Audits" value={audits.length} icon={ClipboardList} color="#3b82f6" trend="live" />
        <KPICard label="Pending Audits" value={pendingQ.data?.length ?? "—"} icon={AlertTriangle} color="#f59e0b" trend="needs completion" />
        <KPICard label="Avg Compliance Score" value={`${avgCompliance}/100`} icon={ShieldCheck} color="#10b981" trend="completed audits" />
        <KPICard label="Fraud Risk Flags" value={fraudFlags} icon={ShieldAlert} color="#f43f5e" trend="AI-detected" up={fraudFlags === 0} />
      </div>

      {canManage && <ScheduleAuditForm outlets={outlets} />}

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        <GlassCard className="xl:col-span-2 p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Compliance Score Trend</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Historical compliance scores across completed audits</p>
          {trendQ.isLoading ? <CardSkeleton /> : (trendQ.data || []).length === 0 ? (
            <EmptyState title="No completed audit scores yet" />
          ) : (
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={trendQ.data} margin={{ left: -10, right: 10 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="currentColor" className="text-slate-200 dark:text-slate-800" vertical={false} />
                <XAxis dataKey="date" tick={{ fontSize: 11, fill: "#94a3b8" }} axisLine={false} tickLine={false} />
                <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: "#94a3b8" }} axisLine={false} tickLine={false} width={35} />
                <Tooltip content={<ChartTooltip />} />
                <Line type="monotone" dataKey="compliance_score" name="Compliance Score" stroke="#10b981" strokeWidth={2.5} dot={{ r: 3 }} />
              </LineChart>
            </ResponsiveContainer>
          )}
        </GlassCard>

        <GlassCard className="p-5">
          <div className="flex items-center gap-2 mb-1">
            <CalendarClock size={16} className="text-rose-500" />
            <h2 className="font-semibold text-slate-900 dark:text-white">Expiring Evidence</h2>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-3">Certificates &amp; licenses expiring within 30 days</p>
          {expiringQ.isLoading ? <CardSkeleton /> : (expiringQ.data || []).length === 0 ? (
            <EmptyState title="No expiring evidence" />
          ) : (
            <div className="space-y-2 max-h-[220px] overflow-y-auto pr-1">
              {expiringQ.data.map((e) => (
                <div key={e.id} className="rounded-lg border border-slate-100 dark:border-slate-800 p-2.5 flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <p className="text-xs font-medium text-slate-800 dark:text-slate-100 truncate capitalize">{e.evidence_type}: {e.description || `#${e.id}`}</p>
                    <p className="text-[11px] text-slate-400">{outletNameById[e.outlet_id] || `Outlet ${e.outlet_id}`} · {e.expiry_date}</p>
                  </div>
                  <StatusBadge label={e.is_expired ? "Expired" : "Expiring"} tone={e.is_expired ? "danger" : "warning"} />
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      </div>

      <GlassCard className="p-5">
        <h2 className="font-semibold text-slate-900 dark:text-white mb-1">AI Risk Overview</h2>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Every completed audit, scored by risk (highest first)</p>
        {riskQ.isLoading ? <CardSkeleton /> : riskQ.isError ? (
          <ErrorState message="Couldn't load risk overview." onRetry={riskQ.refetch} />
        ) : riskQ.data.length === 0 ? <EmptyState title="No completed audits yet" /> : (
          <DataTable
            searchKeys={[]}
            columns={[
              { key: "outlet_id", label: "Outlet", sortable: true, render: (r) => outletNameById[r.outlet_id] || `#${r.outlet_id}` },
              { key: "compliance_score", label: "Compliance Score", sortable: true },
              { key: "violation_count", label: "Violations", sortable: true },
              { key: "risk_score", label: "Risk Score", sortable: true },
              { key: "fraud_risk_flag", label: "Fraud Risk", render: (r) => r.fraud_risk_flag ? <StatusBadge label="Flagged" tone="danger" /> : <StatusBadge label="Clear" tone="success" /> },
              { key: "recommendation", label: "AI Recommendation" },
            ]}
            rows={riskQ.data}
          />
        )}
      </GlassCard>

      <AuditWorkspacePanel audits={audits} outletNameById={outletNameById} canManage={canManage} />

      <GlassCard className="p-5">
        <h2 className="font-semibold text-slate-900 dark:text-white mb-1">All Audits</h2>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Scheduled, pending, and completed</p>
        {auditsQ.isLoading ? <CardSkeleton /> : auditsQ.isError ? (
          <ErrorState message="Couldn't load audits." onRetry={auditsQ.refetch} />
        ) : (
          <DataTable
            searchKeys={["auditor_name", "status"]}
            columns={[
              { key: "id", label: "ID", sortable: true },
              { key: "outlet_id", label: "Outlet", sortable: true, render: (r) => outletNameById[r.outlet_id] || `#${r.outlet_id}` },
              { key: "scheduled_date", label: "Scheduled", sortable: true },
              { key: "status", label: "Status", render: (r) => (
                <StatusBadge label={r.status} tone={r.status === "completed" ? "success" : r.status === "overdue" ? "danger" : "warning"} />
              ) },
              { key: "compliance_score", label: "Compliance Score", sortable: true, render: (r) => r.compliance_score ?? "—" },
              { key: "risk_score", label: "Risk Score", sortable: true, render: (r) => r.risk_score ?? "—" },
              { key: "auditor_name", label: "Auditor", render: (r) => r.auditor_name || "—" },
            ]}
            rows={audits}
          />
        )}
      </GlassCard>
    </div>
  );
}
