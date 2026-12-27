import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  OctagonX,
  Play,
  ShieldAlert,
  ShieldCheck,
  ShieldOff,
} from "lucide-react";

import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, EmptyState } from "../../components/common/States";
import { orchestrationService } from "../../services/orchestrationService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";

const riskTone = { LOW: "success", MEDIUM: "warning", HIGH: "danger", CRITICAL: "danger" };
const decTone = { AUTO_EXECUTE: "success", REQUIRE_HUMAN_APPROVAL: "warning", REJECT: "danger" };

export default function RiskAutonomyTab() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const toast = useToast();
  const isAdmin = user?.role === "admin";

  const [controlReason, setControlReason] = useState("");
  const [confirmAction, setConfirmAction] = useState(null); // { label, fn }
  const [formErr, setFormErr] = useState("");

  const statusQ = useQuery({ queryKey: ["orchestration", "autonomy", "status"], queryFn: () => orchestrationService.autonomyStatus() });
  const decQ = useQuery({ queryKey: ["orchestration", "autonomy", "decisions"], queryFn: () => orchestrationService.autonomyDecisions() });
  const polQ = useQuery({ queryKey: ["orchestration", "autonomy", "policies"], queryFn: () => orchestrationService.autonomyPolicies() });
  const auditQ = useQuery({ queryKey: ["orchestration", "autonomy", "audit"], queryFn: () => orchestrationService.autonomyAudit() });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["orchestration", "autonomy"] });

  const runControl = useMutation({
    mutationFn: ({ fn }) => fn(),
    onSuccess: () => {
      setFormErr("");
      setControlReason("");
      setConfirmAction(null);
      invalidate();
      toast?.success?.("Autonomy control updated and audited.");
    },
    onError: (err) => {
      setConfirmAction(null);
      setFormErr(err?.response?.data?.detail || err?.response?.data?.message || "Control update rejected.");
    },
  });

  const controls = statusQ.data?.controls || {};
  const riskDist = statusQ.data?.risk_distribution || {};
  const metrics = statusQ.data?.execution_metrics || {};
  const decisions = decQ.data?.items || [];
  const policies = polQ.data?.items || [];
  const auditItems = auditQ.data?.items || [];

  const requestControl = (label, fn) => {
    const clean = controlReason.trim();
    if (clean.length < 5) {
      setFormErr("Please enter a reason (min 5 characters) before changing autonomy controls.");
      return;
    }
    setFormErr("");
    setConfirmAction({ label, fn });
  };

  return (
    <div className="space-y-6">
      {/* Status Banner */}
      <div
        className={`rounded-xl border p-4 text-xs flex flex-wrap items-center justify-between gap-3 ${
          controls.emergency_stop_active
            ? "border-rose-300 bg-rose-50 dark:bg-rose-500/10 text-rose-900 dark:text-rose-200"
            : controls.approval_only_mode
            ? "border-amber-300 bg-amber-50 dark:bg-amber-500/10 text-amber-900 dark:text-amber-200"
            : "border-emerald-200 bg-emerald-50/70 dark:bg-emerald-500/10 text-emerald-900 dark:text-emerald-200"
        }`}
      >
        <div className="flex items-center gap-2">
          {controls.emergency_stop_active ? <OctagonX size={16} /> : controls.approval_only_mode ? <ShieldAlert size={16} /> : <ShieldCheck size={16} />}
          <span>
            <strong>Effective Mode: {controls.effective_mode || "LOADING"}</strong>
            {controls.emergency_stop_active && ` — ${controls.emergency_stop_reason || "Halted by admin"}`}
            {!controls.emergency_stop_active && controls.approval_only_mode && " — Global approval-only mode enforced."}
            {!controls.emergency_stop_active && !controls.approval_only_mode && " — Every action requires explicit policy, risk verification, and Phase 4.4 safe-action engine."}
          </span>
        </div>
        <StatusBadge
          label={controls.emergency_stop_active ? "EMERGENCY_STOP" : controls.approval_only_mode ? "APPROVAL_ONLY" : "POLICY_GOVERNED"}
          tone={controls.emergency_stop_active ? "danger" : controls.approval_only_mode ? "warning" : "success"}
        />
      </div>

      {formErr && (
        <div className="rounded-lg border border-rose-300 bg-rose-50 dark:bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-200 flex items-center gap-2">
          <AlertTriangle size={14} /> {formErr}
        </div>
      )}

      {/* Confirmation bar */}
      {confirmAction && (
        <div className="rounded-xl border border-amber-400 bg-amber-50 dark:bg-amber-500/10 p-3.5 text-xs flex flex-wrap items-center justify-between gap-2">
          <span><strong>Confirm:</strong> {confirmAction.label}?</span>
          <div className="flex gap-2">
            <button onClick={() => setConfirmAction(null)} className="px-3 py-1 rounded border border-slate-300 dark:border-slate-700">Cancel</button>
            <button
              onClick={() => runControl.mutate({ fn: confirmAction.fn })}
              disabled={runControl.isPending}
              className="px-3 py-1 rounded bg-rose-600 text-white font-medium"
            >
              Confirm Action
            </button>
          </div>
        </div>
      )}

      {/* KPIs */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Risk LOW / MED</p>
          <p className="text-2xl font-bold mt-1 text-emerald-600">{riskDist.LOW ?? 0} / <span className="text-amber-600">{riskDist.MEDIUM ?? 0}</span></p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Risk HIGH / CRIT</p>
          <p className="text-2xl font-bold mt-1 text-rose-600">{riskDist.HIGH ?? 0} / {riskDist.CRITICAL ?? 0}</p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Executed / Pending</p>
          <p className="text-2xl font-bold mt-1 text-blue-600">{metrics.executed ?? 0} / {metrics.pending_approval ?? 0}</p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Rejected / Blocked</p>
          <p className="text-2xl font-bold mt-1 text-slate-700 dark:text-slate-200">{metrics.rejected ?? 0} / {metrics.blocked ?? 0}</p>
        </GlassCard>
      </div>

      {/* Admin Controls */}
      {isAdmin && (
        <GlassCard className="p-5 space-y-3">
          <h2 className="font-semibold text-slate-900 dark:text-white flex items-center gap-2">
            <ShieldOff size={16} className="text-rose-500" /> Global Autonomy Controls (Admin Only)
          </h2>
          <div className="flex flex-wrap items-center gap-2">
            <input
              value={controlReason}
              onChange={(e) => setControlReason(e.target.value)}
              placeholder="Audit reason (min 5 chars)..."
              className="flex-1 min-w-[220px] text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
            />
            <button
              onClick={() => requestControl("Activate global Emergency Stop", () => orchestrationService.emergencyStop(true, controlReason.trim()))}
              className="inline-flex items-center gap-1 px-3 py-2 rounded-lg text-xs font-medium text-white bg-rose-600 hover:bg-rose-700"
            >
              <OctagonX size={13} /> Emergency Stop
            </button>
            <button
              onClick={() => requestControl("Enable global Approval-Only mode", () => orchestrationService.setApprovalOnlyMode(true, controlReason.trim()))}
              className="inline-flex items-center gap-1 px-3 py-2 rounded-lg text-xs font-medium text-white bg-amber-600 hover:bg-amber-700"
            >
              <ShieldAlert size={13} /> Approval-Only
            </button>
            <button
              onClick={() => requestControl("Resume policy-governed autonomy", () => orchestrationService.resumeAutonomy(controlReason.trim()))}
              className="inline-flex items-center gap-1 px-3 py-2 rounded-lg text-xs font-medium text-white bg-emerald-600 hover:bg-emerald-700"
            >
              <Play size={13} /> Resume Autonomy
            </button>
          </div>
        </GlassCard>
      )}

      {/* Policies & Decisions */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <GlassCard className="p-5 space-y-3">
          <h3 className="font-semibold text-slate-900 dark:text-white">Autonomy Policies ({policies.length})</h3>
          {polQ.isLoading ? <CardSkeleton /> : policies.length === 0 ? (
            <EmptyState title="No autonomy policies configured" description="Defaulting to human approval required for all actions." />
          ) : (
            <div className="space-y-2 max-h-80 overflow-y-auto text-xs">
              {policies.map((p) => (
                <div key={p.policy_key} className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-semibold">{p.policy_key} (v{p.version})</span>
                    <div className="flex gap-1.5">
                      <StatusBadge label={p.is_enabled ? "ENABLED" : "DISABLED"} tone={p.is_enabled ? "success" : "warning"} />
                      {p.is_expired && <StatusBadge label="EXPIRED" tone="danger" />}
                    </div>
                  </div>
                  <p className="text-slate-500">{p.action_type} · max risk: {p.risk_category} · level: {p.autonomy_level}</p>
                  {isAdmin && (
                    <button
                      onClick={() => requestControl(
                        `${p.is_enabled ? "Disable" : "Enable"} policy ${p.policy_key}`,
                        () => orchestrationService.toggleAutonomyPolicy(p.policy_key, !p.is_enabled, controlReason.trim()),
                      )}
                      className="text-[11px] px-2.5 py-1 rounded border border-slate-300 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
                    >
                      {p.is_enabled ? "Disable Policy" : "Enable Policy"}
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </GlassCard>

        <GlassCard className="p-5 space-y-3">
          <h3 className="font-semibold text-slate-900 dark:text-white">Recent Execution Decisions ({decisions.length})</h3>
          {decQ.isLoading ? <CardSkeleton /> : decisions.length === 0 ? (
            <EmptyState title="No execution decisions yet" />
          ) : (
            <div className="space-y-2 max-h-80 overflow-y-auto text-xs">
              {decisions.map((d) => (
                <div key={d.decision_uid} className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-semibold">{d.action_type}</span>
                    <div className="flex gap-1.5">
                      <StatusBadge label={d.risk_level || "UNK"} tone={riskTone[d.risk_level] || "info"} />
                      <StatusBadge label={d.decision} tone={decTone[d.decision] || "info"} />
                    </div>
                  </div>
                  <p className="text-[11px] text-slate-500">Score: {d.risk_score} · Status: {d.execution_status}</p>
                  <p className="text-[11px] text-slate-600 dark:text-slate-300">{(d.decision_reasons || []).join(" ")}</p>
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      </div>

      {/* Audit Timeline */}
      <GlassCard className="p-5 space-y-2">
        <h3 className="font-semibold text-slate-900 dark:text-white">Risk &amp; Autonomy Audit Timeline ({auditItems.length})</h3>
        {auditItems.length === 0 ? (
          <EmptyState title="No audit events yet" />
        ) : (
          <div className="space-y-1.5 max-h-60 overflow-y-auto text-xs">
            {auditItems.map((a) => (
              <div key={a.event_uid} className="border-b border-slate-100 dark:border-slate-800 pb-1.5">
                <span className="font-mono font-medium">{a.event_type}</span> · {a.action_type || a.entity_uid}
                <p className="text-[11px] text-slate-400">{a.actor_email} · {a.from_state || "INIT"} → {a.to_state} · {a.reason}</p>
              </div>
            ))}
          </div>
        )}
      </GlassCard>
    </div>
  );
}
