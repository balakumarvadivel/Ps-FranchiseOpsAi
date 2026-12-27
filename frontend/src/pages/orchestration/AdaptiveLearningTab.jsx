import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  BrainCircuit,
  CheckCircle2,
  RotateCcw,
  ShieldCheck,
  TrendingDown,
  XCircle,
} from "lucide-react";

import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, EmptyState } from "../../components/common/States";
import { orchestrationService } from "../../services/orchestrationService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";

const toneMap = {
  VERIFIED: "success",
  UNVERIFIED: "warning",
  PENDING_OBSERVATION: "info",
  OBSERVED: "info",
  INSUFFICIENT_DATA: "warning",
  INSUFFICIENT_EVIDENCE: "warning",
  EVALUATION_ONLY: "warning",
  SUFFICIENT: "success",
  PROPOSED: "info",
  ACTIVE: "success",
  SUPERSEDED: "info",
  REJECTED: "danger",
  ROLLED_BACK: "warning",
};

const AGENTS = [
  "outlet_performance",
  "inventory",
  "workforce",
  "marketing",
  "audit",
  "intelligence_orchestrator",
  "notification_action",
];

export default function AdaptiveLearningTab() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const toast = useToast();
  const canApprove = ["admin", "regional_manager"].includes(user?.role);

  const [agentKey, setAgentKey] = useState("inventory");
  const [fbType, setFbType] = useState("positive");
  const [fbNotes, setFbNotes] = useState("");
  const [outExpected, setOutExpected] = useState("");
  const [decisionReason, setDecisionReason] = useState("");
  const [formErr, setFormErr] = useState("");

  const fbQ = useQuery({ queryKey: ["orchestration", "learning", "feedback"], queryFn: () => orchestrationService.learningFeedback() });
  const outQ = useQuery({ queryKey: ["orchestration", "learning", "outcomes"], queryFn: () => orchestrationService.learningOutcomes() });
  const evalQ = useQuery({ queryKey: ["orchestration", "learning", "evaluations"], queryFn: () => orchestrationService.learningEvaluations() });
  const profQ = useQuery({ queryKey: ["orchestration", "learning", "profiles"], queryFn: () => orchestrationService.learningProfiles() });
  const auditQ = useQuery({ queryKey: ["orchestration", "learning", "audit"], queryFn: () => orchestrationService.learningAudit() });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["orchestration", "learning"] });

  const fbMutation = useMutation({
    mutationFn: () =>
      orchestrationService.submitFeedback({
        agent_key: agentKey,
        feedback_type: fbType,
        notes: fbNotes.trim(),
        confidence: 80,
      }),
    onSuccess: () => {
      setFormErr("");
      setFbNotes("");
      invalidate();
      toast?.success?.("Feedback recorded (UNVERIFIED until reviewed).");
    },
    onError: (err) => setFormErr(err?.response?.data?.detail || err?.response?.data?.message || "Feedback rejected."),
  });

  const evalMutation = useMutation({
    mutationFn: () => orchestrationService.runEvaluation({ agent_key: agentKey, window_days: 30 }),
    onSuccess: (ev) => {
      setFormErr("");
      invalidate();
      toast?.success?.(`Evaluation completed: ${ev.evidence_quality_status}`);
    },
    onError: (err) => setFormErr(err?.response?.data?.detail || err?.response?.data?.message || "Evaluation failed."),
  });

  const outMutation = useMutation({
    mutationFn: () =>
      orchestrationService.recordOutcome({
        agent_key: agentKey,
        expected_summary: outExpected.trim(),
      }),
    onSuccess: () => {
      setFormErr("");
      setOutExpected("");
      invalidate();
      toast?.success?.("Pending outcome recorded.");
    },
    onError: (err) => setFormErr(err?.response?.data?.detail || err?.response?.data?.message || "Outcome rejected."),
  });

  const approveMutation = useMutation({
    mutationFn: (uid) => orchestrationService.approveProfile(uid, (decisionReason || "Approved after governance review.").trim()),
    onSuccess: () => { setFormErr(""); setDecisionReason(""); invalidate(); toast?.success?.("Learning profile approved & activated."); },
    onError: (err) => setFormErr(err?.response?.data?.detail || err?.response?.data?.message || "Approval blocked."),
  });

  const rejectMutation = useMutation({
    mutationFn: (uid) => orchestrationService.rejectProfile(uid, (decisionReason || "Rejected after governance review.").trim()),
    onSuccess: () => { setFormErr(""); setDecisionReason(""); invalidate(); toast?.success?.("Learning profile rejected."); },
    onError: (err) => setFormErr(err?.response?.data?.detail || err?.response?.data?.message || "Rejection failed."),
  });

  const rollbackMutation = useMutation({
    mutationFn: (uid) => orchestrationService.rollbackProfile(uid, (decisionReason || "Rolled back by reviewer.").trim()),
    onSuccess: () => { setFormErr(""); setDecisionReason(""); invalidate(); toast?.success?.("Profile rolled back safely."); },
    onError: (err) => setFormErr(err?.response?.data?.detail || err?.response?.data?.message || "Rollback failed."),
  });

  const feedback = fbQ.data?.items || [];
  const outcomes = outQ.data?.items || [];
  const evaluations = evalQ.data?.items || [];
  const profiles = profQ.data?.items || [];
  const auditItems = auditQ.data?.items || [];

  const verifiedOutCount = outcomes.filter((o) => o.verification_status === "VERIFIED").length;
  const activeProfCount = profiles.filter((p) => p.status === "ACTIVE").length;
  const degradedCount = evaluations.filter((e) => e.degradation_detected).length;

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-emerald-200 dark:border-emerald-500/30 bg-emerald-50/60 dark:bg-emerald-500/10 p-3.5 text-xs text-emerald-900 dark:text-emerald-200 flex items-center gap-2">
        <ShieldCheck size={15} className="shrink-0" />
        <span>
          <strong>Governed Adaptive Learning:</strong> Agents cannot alter their own permissions, policies, or execution limits. Unverified feedback is never treated as ground truth, and profile activations require independent human approval.
        </span>
      </div>

      {formErr && (
        <div className="rounded-lg border border-rose-300 bg-rose-50 dark:bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-200 flex items-center gap-2">
          <AlertTriangle size={14} /> {formErr}
        </div>
      )}

      {/* Overview KPIs */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Feedback Items</p>
          <p className="text-2xl font-bold mt-1">{feedback.length}</p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Verified Outcomes</p>
          <p className="text-2xl font-bold mt-1 text-emerald-600">{verifiedOutCount}/{outcomes.length}</p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Active Profiles</p>
          <p className="text-2xl font-bold mt-1 text-blue-600">{activeProfCount}</p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Degradation Warnings</p>
          <p className="text-2xl font-bold mt-1 text-rose-600">{degradedCount}</p>
        </GlassCard>
      </div>

      {/* Controls */}
      <GlassCard className="p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-semibold text-slate-900 dark:text-white flex items-center gap-2">
            <BrainCircuit size={16} className="text-blue-500" /> Feedback, Outcome &amp; Evaluation Controls
          </h2>
          <select
            value={agentKey}
            onChange={(e) => setAgentKey(e.target.value)}
            className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-1.5"
          >
            {AGENTS.map((a) => <option key={a} value={a}>{a}</option>)}
          </select>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
          <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 space-y-2.5">
            <p className="text-xs font-semibold">Submit Structured Feedback</p>
            <select value={fbType} onChange={(e) => setFbType(e.target.value)} className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2">
              <option value="positive">positive</option>
              <option value="negative">negative</option>
              <option value="neutral">neutral</option>
              <option value="correction">correction</option>
            </select>
            <textarea
              rows={2}
              value={fbNotes}
              onChange={(e) => setFbNotes(e.target.value)}
              placeholder="Provide evidence-backed feedback (min 5 chars)..."
              className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
            />
            <button
              onClick={() => fbMutation.mutate()}
              disabled={fbMutation.isPending || fbNotes.trim().length < 5}
              className="px-3 py-1.5 rounded-lg text-xs font-medium text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-60"
            >
              Submit Feedback
            </button>
          </div>

          <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-4 space-y-2.5">
            <p className="text-xs font-semibold">Record Expected Outcome &amp; Evaluate</p>
            <textarea
              rows={2}
              value={outExpected}
              onChange={(e) => setOutExpected(e.target.value)}
              placeholder="Describe expected outcome to track..."
              className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
            />
            <div className="flex flex-wrap gap-2">
              <button
                onClick={() => outMutation.mutate()}
                disabled={outMutation.isPending || outExpected.trim().length < 3}
                className="px-3 py-1.5 rounded-lg text-xs font-medium text-white bg-emerald-600 hover:bg-emerald-700 disabled:opacity-60"
              >
                Record Pending Outcome
              </button>
              <button
                onClick={() => evalMutation.mutate()}
                disabled={evalMutation.isPending}
                className="px-3 py-1.5 rounded-lg text-xs font-medium border border-slate-300 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
              >
                Run 30d Evaluation
              </button>
            </div>
          </div>
        </div>
      </GlassCard>

      {/* Evaluations & Profiles */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <GlassCard className="p-5 space-y-3">
          <h3 className="font-semibold text-slate-900 dark:text-white">Evaluation History ({evaluations.length})</h3>
          {evalQ.isLoading ? <CardSkeleton /> : evaluations.length === 0 ? (
            <EmptyState title="No evaluations yet" />
          ) : (
            <div className="space-y-2 max-h-80 overflow-y-auto">
              {evaluations.map((ev) => (
                <div key={ev.evaluation_uid} className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 text-xs space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-semibold">{ev.agent_key}</span>
                    <div className="flex gap-1.5">
                      <StatusBadge label={ev.evidence_quality_status} tone={toneMap[ev.evidence_quality_status] || "info"} />
                      {ev.degradation_detected && (
                        <span className="inline-flex items-center gap-1 text-[10px] font-semibold text-rose-600">
                          <TrendingDown size={12} /> Degraded
                        </span>
                      )}
                    </div>
                  </div>
                  <p className="text-slate-600 dark:text-slate-300">{ev.explanation}</p>
                  <p className="text-[11px] text-slate-400">
                    Samples: {ev.sample_size_total} (fb={ev.verified_feedback_count}, out={ev.verified_outcome_count}, missing={ev.unverified_or_missing_count}, dup={ev.duplicate_evidence_count})
                  </p>
                </div>
              ))}
            </div>
          )}
        </GlassCard>

        <GlassCard className="p-5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="font-semibold text-slate-900 dark:text-white">Learning Profiles ({profiles.length})</h3>
            {canApprove && (
              <input
                value={decisionReason}
                onChange={(e) => setDecisionReason(e.target.value)}
                placeholder="Decision reason..."
                className="text-[11px] rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2 py-1 w-44"
              />
            )}
          </div>
          {profQ.isLoading ? <CardSkeleton /> : profiles.length === 0 ? (
            <EmptyState title="No learning profiles proposed yet" />
          ) : (
            <div className="space-y-2 max-h-80 overflow-y-auto">
              {profiles.map((p) => (
                <div key={p.profile_uid} className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 text-xs space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-semibold">{p.agent_key} v{p.version}</span>
                    <StatusBadge label={p.status} tone={toneMap[p.status] || "info"} />
                  </div>
                  <p className="text-[11px] font-mono text-slate-500">{JSON.stringify(p.parameters)}</p>
                  {canApprove && p.status === "PROPOSED" && (
                    <div className="flex gap-2 pt-1">
                      <button onClick={() => approveMutation.mutate(p.profile_uid)} className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-emerald-600 text-white text-[11px]">
                        <CheckCircle2 size={11} /> Approve
                      </button>
                      <button onClick={() => rejectMutation.mutate(p.profile_uid)} className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-rose-300 text-rose-600 text-[11px]">
                        <XCircle size={11} /> Reject
                      </button>
                    </div>
                  )}
                  {canApprove && p.status === "ACTIVE" && (
                    <button onClick={() => rollbackMutation.mutate(p.profile_uid)} className="inline-flex items-center gap-1 px-2.5 py-1 rounded border border-amber-300 text-amber-700 text-[11px]">
                      <RotateCcw size={11} /> Rollback
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      </div>

      {/* Feedback & Audit */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <GlassCard className="p-5 space-y-2">
          <h3 className="font-semibold text-slate-900 dark:text-white">Feedback History ({feedback.length})</h3>
          {feedback.length === 0 ? <EmptyState title="No feedback submitted yet" /> : (
            <div className="space-y-1.5 max-h-60 overflow-y-auto text-xs">
              {feedback.map((f) => (
                <div key={f.feedback_uid} className="rounded border border-slate-200 dark:border-slate-800 p-2.5 flex justify-between gap-2">
                  <div>
                    <span className="font-mono font-semibold">{f.agent_key}</span> · {f.feedback_type}
                    <p className="text-slate-500">{f.notes}</p>
                  </div>
                  <StatusBadge label={f.verification_status} tone={toneMap[f.verification_status] || "info"} />
                </div>
              ))}
            </div>
          )}
        </GlassCard>

        <GlassCard className="p-5 space-y-2">
          <h3 className="font-semibold text-slate-900 dark:text-white">Learning Audit History ({auditItems.length})</h3>
          {auditItems.length === 0 ? <EmptyState title="No learning audit events yet" /> : (
            <div className="space-y-1.5 max-h-60 overflow-y-auto text-xs">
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
