import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  ExternalLink,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  UserCheck,
} from "lucide-react";

import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, EmptyState } from "../../components/common/States";
import { orchestrationService } from "../../services/orchestrationService";
import { useToast } from "../../context/ToastContext";

const DECISION_TYPES = [
  { value: "SELECT_PREFERRED_RESULT", label: "Select Preferred Result" },
  { value: "ACCEPT_AGENT_RESULT", label: "Accept Agent Result" },
  { value: "REJECT_AGENT_RESULT", label: "Reject Agent Result" },
  { value: "REQUEST_REANALYSIS", label: "Request Reanalysis" },
  { value: "MARK_UNRESOLVED", label: "Mark Unresolved" },
];

const statusTone = {
  RESOLVED: "success",
  DETECTED: "danger",
  NEEDS_HUMAN_REVIEW: "danger",
  PENDING_APPROVAL: "warning",
  READY_IN_ACTION_ENGINE: "info",
  REQUIRES_REVIEW: "danger",
  PROPOSED: "info",
  pending_approval: "warning",
  pending: "warning",
  ready: "info",
  approved: "success",
  rejected: "danger",
  completed: "success",
};

export default function HumanReviewTab({ runDetail, results, conflicts, onSelectRun }) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const runUid = runDetail?.run_uid;

  const [activeConflictUid, setActiveConflictUid] = useState(null);
  const [decisionType, setDecisionType] = useState("SELECT_PREFERRED_RESULT");
  const [selectedResultUid, setSelectedResultUid] = useState("");
  const [reason, setReason] = useState("");
  const [reanalysisReason, setReanalysisReason] = useState("");

  const [propSourceUid, setPropSourceUid] = useState("");
  const [propActionType, setPropActionType] = useState("internal_notification");
  const [propTitle, setPropTitle] = useState("");
  const [propJustification, setPropJustification] = useState("");
  const [propPayloadJson, setPropPayloadJson] = useState(
    JSON.stringify({ title: "Orchestration Follow-up", message: "Review outlet findings.", severity: "medium" }, null, 2),
  );
  const [formError, setFormError] = useState("");

  const resolutionsQ = useQuery({
    queryKey: ["orchestration", "resolutions", runUid],
    queryFn: () => orchestrationService.getResolutions(runUid),
    enabled: Boolean(runUid),
  });

  const proposalsQ = useQuery({
    queryKey: ["orchestration", "proposals", runUid],
    queryFn: () => orchestrationService.getProposals(runUid),
    enabled: Boolean(runUid),
  });

  const actionTypesQ = useQuery({
    queryKey: ["orchestration", "action-types"],
    queryFn: orchestrationService.actionTypes,
  });

  const currentConflict = conflicts.find((c) => c.conflict_uid === activeConflictUid) || conflicts[0] || null;

  const conflictResQ = useQuery({
    queryKey: ["orchestration", "conflict-resolution", runUid, currentConflict?.conflict_uid],
    queryFn: () => orchestrationService.getConflictResolution(runUid, currentConflict.conflict_uid),
    enabled: Boolean(runUid && currentConflict?.conflict_uid),
  });

  const resolveMutation = useMutation({
    mutationFn: () => {
      const needsUid = ["ACCEPT_AGENT_RESULT", "REJECT_AGENT_RESULT", "SELECT_PREFERRED_RESULT"].includes(decisionType);
      const effUid = selectedResultUid || currentConflict?.involved_result_uids?.[0] || "";
      return orchestrationService.resolveConflict(runUid, currentConflict.conflict_uid, {
        decision_type: decisionType,
        selected_result_uid: needsUid ? effUid : undefined,
        reason: reason.trim(),
      });
    },
    onSuccess: (data) => {
      setFormError("");
      setReason("");
      queryClient.invalidateQueries({ queryKey: ["orchestration"] });
      toast?.success?.(`Conflict decision recorded (${data.conflict.status}). No operational action executed.`);
    },
    onError: (err) => {
      const msg = err?.response?.data?.detail || err?.response?.data?.message || "Failed to resolve conflict.";
      setFormError(msg);
      toast?.error?.(msg);
    },
  });

  const reanalysisMutation = useMutation({
    mutationFn: () =>
      orchestrationService.reanalyzeConflict(runUid, currentConflict.conflict_uid, {
        reason: (reanalysisReason || reason).trim(),
        execute_immediately: false,
      }),
    onSuccess: (data) => {
      setFormError("");
      setReanalysisReason("");
      queryClient.invalidateQueries({ queryKey: ["orchestration"] });
      toast?.success?.(`Reanalysis run created (${data.new_run?.run_uid?.slice(0, 10)}).`);
      if (data.new_run?.run_uid && onSelectRun) onSelectRun(data.new_run.run_uid);
    },
    onError: (err) => {
      const msg = err?.response?.data?.detail || err?.response?.data?.message || "Reanalysis request rejected.";
      setFormError(msg);
      toast?.error?.(msg);
    },
  });

  const proposalMutation = useMutation({
    mutationFn: () => {
      let parsedPayload;
      try {
        parsedPayload = JSON.parse(propPayloadJson);
      } catch {
        throw new Error("Action payload must be valid JSON.");
      }
      const effSourceUid = propSourceUid || results.find((r) => r.validation_status === "VALID")?.result_uid || "";
      return orchestrationService.createProposal(runUid, {
        source_result_uid: effSourceUid,
        action_type: propActionType,
        title: propTitle.trim() || undefined,
        payload: parsedPayload,
        business_justification: propJustification.trim(),
        evidence_refs: [{ source: "orchestration_result", result_uid: effSourceUid }],
        conflict_uid: currentConflict && !currentConflict.requires_human_review ? currentConflict.conflict_uid : undefined,
      });
    },
    onSuccess: (data) => {
      setFormError("");
      setPropJustification("");
      setPropTitle("");
      queryClient.invalidateQueries({ queryKey: ["orchestration"] });
      toast?.success?.(`Proposal registered (${data.status}). NOT executed.`);
    },
    onError: (err) => {
      const msg = err?.response?.data?.detail || err?.response?.data?.message || err?.message || "Proposal rejected.";
      setFormError(msg);
      toast?.error?.(msg);
    },
  });

  if (!runDetail) {
    return <EmptyState title="Select an orchestration run" description="Choose a run to review conflicts, record human decisions, or submit controlled action proposals." />;
  }

  const resolutions = resolutionsQ.data?.resolutions || [];
  const proposals = proposalsQ.data?.proposals || [];
  const validResults = results.filter((r) => r.validation_status === "VALID");
  const actionTypes = actionTypesQ.data?.action_types || [];
  const involvedResults = currentConflict
    ? results.filter((r) => (currentConflict.involved_result_uids || []).includes(r.result_uid))
    : [];

  return (
    <div className="space-y-6">
      {/* Separation-of-Concerns Banner */}
      <div className="rounded-xl border border-purple-200 dark:border-purple-500/30 bg-purple-50/60 dark:bg-purple-500/10 p-3.5 text-xs text-purple-900 dark:text-purple-200 flex items-start gap-2">
        <ShieldCheck size={16} className="shrink-0 mt-0.5" />
        <div>
          <strong>Strict Governance Separation:</strong>{" "}
          <span>1) Conflict Resolution</span> → <span>2) Action Proposal</span> → <span>3) Existing Approval Inbox</span> → <span>4) Safe Action Execution Engine</span>.
          Resolving a conflict or creating a proposal <strong>never</strong> approves or executes business mutations.
        </div>
      </div>

      {formError && (
        <div className="rounded-lg border border-rose-300 bg-rose-50 dark:bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-200 flex items-center gap-2">
          <ShieldAlert size={14} /> {formError}
        </div>
      )}

      {/* Conflict Resolution Panel */}
      <GlassCard className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="font-semibold text-slate-900 dark:text-white flex items-center gap-2">
              <UserCheck size={16} className="text-purple-500" /> Conflict Review &amp; Human Decision
            </h2>
            <p className="text-xs text-slate-500">Reviewer identity is bound server-side from your authenticated JWT session.</p>
          </div>
          {currentConflict && <StatusBadge label={currentConflict.status} tone={statusTone[currentConflict.status] || "info"} />}
        </div>

        {conflicts.length === 0 ? (
          <EmptyState title="No conflicts in this run" description="You may still submit a controlled action proposal from a validated agent result below." />
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="space-y-2">
              {conflicts.map((c) => (
                <button
                  key={c.conflict_uid}
                  onClick={() => { setActiveConflictUid(c.conflict_uid); setSelectedResultUid(c.involved_result_uids?.[0] || ""); }}
                  className={`w-full text-left rounded-xl border p-3 ${
                    currentConflict?.conflict_uid === c.conflict_uid
                      ? "border-purple-500 bg-purple-50/50 dark:bg-purple-500/10"
                      : "border-slate-200 dark:border-slate-800"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold truncate">{c.title}</span>
                    <StatusBadge label={c.status} tone={statusTone[c.status] || "info"} />
                  </div>
                  <p className="text-[11px] text-slate-400 mt-1">{(c.involved_agents || []).join(" vs ")}</p>
                </button>
              ))}
            </div>

            {currentConflict && (
              <div className="lg:col-span-2 space-y-4">
                <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 space-y-3">
                  <p className="text-sm font-semibold text-slate-900 dark:text-white">{currentConflict.title}</p>
                  <p className="text-xs text-slate-600 dark:text-slate-300">{currentConflict.description}</p>
                  <p className="text-[11px] text-slate-500">{currentConflict.resolution_explanation}</p>

                  {/* Competing Findings */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 pt-1">
                    {involvedResults.map((r) => (
                      <div key={r.result_uid} className="rounded-lg bg-slate-50 dark:bg-slate-900/60 border border-slate-200 dark:border-slate-800 p-3">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-semibold font-mono">{r.agent_key}</span>
                          <StatusBadge label={r.signal_direction} tone={r.severity === "high" || r.severity === "critical" ? "danger" : "info"} />
                        </div>
                        <p className="text-xs text-slate-600 dark:text-slate-300 mt-1">{r.summary}</p>
                        <p className="text-[10px] text-slate-400 mt-1 font-mono">
                          UID: {r.result_uid.slice(0, 10)} · Freshness: {r.data_timestamp ? new Date(r.data_timestamp).toLocaleString("en-IN") : "N/A"}
                        </p>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Decision Form */}
                {["DETECTED", "NEEDS_HUMAN_REVIEW"].includes(currentConflict.status) ? (
                  <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 space-y-3">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div>
                        <label className="text-xs font-medium text-slate-500 block mb-1">Decision Type</label>
                        <select
                          value={decisionType}
                          onChange={(e) => setDecisionType(e.target.value)}
                          className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
                        >
                          {DECISION_TYPES.map((d) => (
                            <option key={d.value} value={d.value}>{d.label}</option>
                          ))}
                        </select>
                      </div>
                      {["ACCEPT_AGENT_RESULT", "REJECT_AGENT_RESULT", "SELECT_PREFERRED_RESULT"].includes(decisionType) && (
                        <div>
                          <label className="text-xs font-medium text-slate-500 block mb-1">Target Agent Result</label>
                          <select
                            value={selectedResultUid || currentConflict.involved_result_uids?.[0] || ""}
                            onChange={(e) => setSelectedResultUid(e.target.value)}
                            className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
                          >
                            {involvedResults.map((r) => (
                              <option key={r.result_uid} value={r.result_uid}>
                                {r.agent_key} — {r.signal_direction} ({r.result_uid.slice(0, 8)})
                              </option>
                            ))}
                          </select>
                        </div>
                      )}
                    </div>
                    <div>
                      <label className="text-xs font-medium text-slate-500 block mb-1">Reviewer Reason (required, min 5 chars)</label>
                      <textarea
                        rows={2}
                        value={reason}
                        onChange={(e) => setReason(e.target.value)}
                        placeholder="Explain why you selected, rejected, or escalated this finding..."
                        className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
                      />
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <button
                        onClick={() => resolveMutation.mutate()}
                        disabled={resolveMutation.isPending || reason.trim().length < 5}
                        className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium text-white bg-purple-600 hover:bg-purple-700 disabled:opacity-60"
                      >
                        <CheckCircle2 size={14} /> {resolveMutation.isPending ? "Saving..." : "Submit Decision"}
                      </button>
                      <button
                        onClick={() => reanalysisMutation.mutate()}
                        disabled={reanalysisMutation.isPending || (reanalysisReason || reason).trim().length < 5}
                        className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium border border-slate-300 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800 disabled:opacity-60"
                      >
                        <RefreshCw size={14} /> Request Bounded Reanalysis
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="rounded-lg bg-emerald-50/70 dark:bg-emerald-500/10 border border-emerald-200 dark:border-emerald-500/30 p-3 text-xs text-emerald-800 dark:text-emerald-200">
                    Conflict resolved ({currentConflict.status}). All original agent results remain preserved in audit history.
                  </div>
                )}

                {/* Reanalysis History */}
                {(conflictResQ.data?.reanalysis_requests || []).length > 0 && (
                  <div className="text-xs space-y-1.5">
                    <p className="font-semibold text-slate-600 dark:text-slate-300">Linked Reanalysis Runs</p>
                    {conflictResQ.data.reanalysis_requests.map((rr) => (
                      <div key={rr.request_uid} className="flex items-center justify-between rounded-lg border border-slate-200 dark:border-slate-800 px-3 py-2">
                        <span>Attempt #{rr.attempt_number} (depth {rr.reanalysis_depth}) · {rr.reason}</span>
                        <StatusBadge label={rr.status} tone="info" />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {/* Resolution Audit History */}
        {resolutions.length > 0 && (
          <div className="pt-3 border-t border-slate-200/70 dark:border-slate-800 space-y-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
              Resolution Audit History ({resolutions.length})
            </h3>
            {resolutions.map((res) => (
              <div key={res.resolution_uid} className="text-xs rounded-lg border border-slate-200/80 dark:border-slate-800 p-2.5 flex flex-wrap justify-between gap-2">
                <div>
                  <span className="font-semibold font-mono">{res.decision_type}</span>{" "}
                  {res.selected_agent_key && <span className="text-blue-600">→ {res.selected_agent_key}</span>}
                  <p className="text-slate-500 mt-0.5">{res.reason}</p>
                </div>
                <div className="text-right text-[11px] text-slate-400">
                  <p>{res.reviewer_email}</p>
                  <p>{res.previous_conflict_status} → {res.resulting_conflict_status}</p>
                </div>
              </div>
            ))}
          </div>
        )}
      </GlassCard>

      {/* Controlled Action Proposal Panel */}
      <GlassCard className="p-5 space-y-4">
        <div>
          <h2 className="font-semibold text-slate-900 dark:text-white flex items-center gap-2">
            <Send size={16} className="text-blue-500" /> Controlled Action Proposals
          </h2>
          <p className="text-xs text-slate-500">
            Submits allowlisted actions into the existing Safe Action Engine &amp; Approval Inbox. Never executes directly.
          </p>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="space-y-3 rounded-xl border border-slate-200 dark:border-slate-800 p-4">
            <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Create Controlled Proposal</p>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label className="text-[11px] text-slate-500 block mb-1">Source Result</label>
                <select
                  value={propSourceUid || validResults[0]?.result_uid || ""}
                  onChange={(e) => setPropSourceUid(e.target.value)}
                  className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
                >
                  {validResults.map((r) => (
                    <option key={r.result_uid} value={r.result_uid}>
                      {r.agent_key} ({r.signal_direction})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="text-[11px] text-slate-500 block mb-1">Registered Action Type</label>
                <select
                  value={propActionType}
                  onChange={(e) => setPropActionType(e.target.value)}
                  className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
                >
                  {actionTypes.map((at) => (
                    <option key={at.action_type} value={at.action_type}>
                      {at.action_type} ({at.risk_class}{at.requires_approval ? ", approval req" : ""})
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div>
              <label className="text-[11px] text-slate-500 block mb-1">Proposal Title (optional)</label>
              <input
                value={propTitle}
                onChange={(e) => setPropTitle(e.target.value)}
                placeholder="e.g., Restock alert follow-up"
                className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
              />
            </div>
            <div>
              <label className="text-[11px] text-slate-500 block mb-1">Business Justification (min 10 chars)</label>
              <textarea
                rows={2}
                value={propJustification}
                onChange={(e) => setPropJustification(e.target.value)}
                placeholder="State business reason referencing verified findings..."
                className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
              />
            </div>
            <div>
              <label className="text-[11px] text-slate-500 block mb-1">Action Payload (JSON, validated server-side)</label>
              <textarea
                rows={4}
                value={propPayloadJson}
                onChange={(e) => setPropPayloadJson(e.target.value)}
                className="w-full font-mono text-[11px] rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
              />
            </div>
            <button
              onClick={() => proposalMutation.mutate()}
              disabled={proposalMutation.isPending || validResults.length === 0 || propJustification.trim().length < 10}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-60"
            >
              <Send size={13} /> {proposalMutation.isPending ? "Submitting..." : "Submit Action Proposal"}
            </button>
          </div>

          <div className="space-y-2.5">
            <p className="text-xs font-semibold text-slate-700 dark:text-slate-200">Submitted Proposals ({proposals.length})</p>
            {proposalsQ.isLoading ? (
              <CardSkeleton />
            ) : proposals.length === 0 ? (
              <EmptyState title="No action proposals yet" description="Create a controlled proposal from a validated agent result." />
            ) : (
              proposals.map((p) => (
                <div key={p.proposal_uid} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 space-y-1.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold font-mono">{p.action_type}</span>
                    <div className="flex gap-1.5">
                      <StatusBadge label={p.status} tone={statusTone[p.status] || "info"} />
                      <StatusBadge label={p.is_executed ? "EXECUTED" : "NOT EXECUTED"} tone={p.is_executed ? "success" : "warning"} />
                    </div>
                  </div>
                  <p className="text-slate-600 dark:text-slate-300">{p.business_justification}</p>
                  <p className="text-[11px] text-slate-400">
                    Risk: <strong>{p.risk_class}</strong> · Action #{p.action_record_id} ({p.action_status || "unknown"})
                    {p.approval_request_number ? ` · Approval ${p.approval_request_number} (${p.approval_status})` : " · No approval required (still not executed)"}
                  </p>
                  <div className="flex flex-wrap gap-3 pt-1">
                    {p.approval_request_id && (
                      <Link to="/app/approvals" className="inline-flex items-center gap-1 text-[11px] font-medium text-blue-600 hover:underline">
                        Open Approval Inbox <ExternalLink size={11} />
                      </Link>
                    )}
                    <Link to="/app/actions" className="inline-flex items-center gap-1 text-[11px] font-medium text-purple-600 hover:underline">
                      Open Action Center <ExternalLink size={11} />
                    </Link>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </GlassCard>
    </div>
  );
}
