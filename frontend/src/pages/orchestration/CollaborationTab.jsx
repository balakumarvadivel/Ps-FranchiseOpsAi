import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  CheckCircle2,
  GitFork,
  MessageSquare,
  Play,
  ShieldAlert,
  XCircle,
} from "lucide-react";

import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, EmptyState, ErrorState } from "../../components/common/States";
import { orchestrationService } from "../../services/orchestrationService";
import { useToast } from "../../context/ToastContext";

const toneMap = {
  CREATED: "info",
  ACTIVE: "warning",
  REQUESTED: "info",
  ACCEPTED: "info",
  RUNNING: "warning",
  FINDINGS_SUBMITTED: "info",
  COMPLETED: "success",
  PARTIALLY_COMPLETED: "warning",
  NEEDS_HUMAN_REVIEW: "danger",
  REJECTED: "danger",
  FAILED: "danger",
  TIMED_OUT: "danger",
  CANCELLED: "warning",
  VALID: "success",
};

export default function CollaborationTab({ runDetail }) {
  const runUid = runDetail?.run_uid;
  const queryClient = useQueryClient();
  const toast = useToast();

  const [policyKey, setPolicyKey] = useState("");
  const [capability, setCapability] = useState("");
  const [purpose, setPurpose] = useState("Verify stockout impact on active campaign proposal.");
  const [formErr, setFormErr] = useState("");

  const policiesQ = useQuery({
    queryKey: ["orchestration", "delegation-policies"],
    queryFn: orchestrationService.delegationPolicies,
  });

  const collabQ = useQuery({
    queryKey: ["orchestration", "collaboration", runUid],
    queryFn: () => orchestrationService.getCollaboration(runUid),
    enabled: Boolean(runUid),
    refetchInterval: 10000,
  });

  const policies = policiesQ.data?.policies || [];
  const activePolicy = policies.find((p) => p.policy_key === policyKey) || policies[0] || null;
  const effCap = capability && activePolicy?.allowed_capabilities?.includes(capability)
    ? capability
    : (activePolicy?.allowed_capabilities?.[0] || "");

  const createDelegMutation = useMutation({
    mutationFn: () =>
      orchestrationService.createDelegation(runUid, {
        requesting_agent_key: activePolicy.source_agent_key,
        target_agent_key: activePolicy.target_agent_key,
        requested_capability: effCap,
        purpose: purpose.trim(),
        shared_context_facts: { objective: runDetail?.objective?.slice(0, 200) || "" },
      }),
    onSuccess: (d) => {
      setFormErr("");
      queryClient.invalidateQueries({ queryKey: ["orchestration"] });
      toast?.success?.(`Delegation requested (${d.requesting_agent_key} → ${d.target_agent_key}).`);
    },
    onError: (err) => {
      const msg = err?.response?.data?.detail || err?.response?.data?.message || "Delegation rejected by policy.";
      setFormErr(msg);
      toast?.error?.(msg);
    },
  });

  const acceptMutation = useMutation({
    mutationFn: (uid) => orchestrationService.acceptDelegation(uid, true),
    onSuccess: (d) => {
      setFormErr("");
      queryClient.invalidateQueries({ queryKey: ["orchestration"] });
      toast?.success?.(`Delegation finished: ${d.status}`);
    },
    onError: (err) => {
      const msg = err?.response?.data?.detail || err?.response?.data?.message || "Delegation execution failed.";
      setFormErr(msg);
      toast?.error?.(msg);
    },
  });

  const rejectMutation = useMutation({
    mutationFn: (uid) => orchestrationService.rejectDelegation(uid, "Rejected during operator review."),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["orchestration"] });
      toast?.success?.("Delegation rejected.");
    },
  });

  if (!runDetail) {
    return <EmptyState title="Select an orchestration run" description="Choose a run to coordinate bounded agent delegations and inspect collaborative findings." />;
  }

  const data = collabQ.data;
  const collab = data?.collaboration;
  const delegations = data?.delegations || [];
  const messages = data?.messages || [];
  const contexts = data?.contexts || [];
  const findings = data?.findings || [];
  const failedCount = delegations.filter((d) => ["FAILED", "TIMED_OUT", "REJECTED"].includes(d.status)).length;

  return (
    <div className="space-y-6">
      {formErr && (
        <div className="rounded-lg border border-rose-300 bg-rose-50 dark:bg-rose-500/10 p-3 text-xs text-rose-700 dark:text-rose-200 flex items-center gap-2">
          <ShieldAlert size={14} /> {formErr}
        </div>
      )}

      {/* Overview Strip */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Collaboration Status</p>
          <p className="text-sm font-bold mt-1">{collab?.status || "NOT STARTED"}</p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Delegations</p>
          <p className="text-2xl font-bold mt-1">{delegations.length}</p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Participating Agents</p>
          <p className="text-2xl font-bold mt-1">{collab?.participating_agents?.length || 0}</p>
        </GlassCard>
        <GlassCard className="p-4">
          <p className="text-[11px] uppercase text-slate-500">Failed / Dup Evidence</p>
          <p className="text-2xl font-bold mt-1 text-amber-600">{failedCount} / {collab?.duplicate_evidence_count || 0}</p>
        </GlassCard>
      </div>

      {/* Request Bounded Delegation */}
      <GlassCard className="p-5 space-y-3">
        <h2 className="font-semibold text-slate-900 dark:text-white flex items-center gap-2">
          <GitFork size={16} className="text-blue-500" /> Request Policy-Validated Delegation
        </h2>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <div>
            <label className="text-xs text-slate-500 block mb-1">Allowlisted Agent Pair</label>
            <select
              value={activePolicy?.policy_key || ""}
              onChange={(e) => { setPolicyKey(e.target.value); setCapability(""); }}
              className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
            >
              {policies.map((p) => (
                <option key={p.policy_key} value={p.policy_key}>{p.policy_key}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-xs text-slate-500 block mb-1">Requested Capability</label>
            <select
              value={effCap}
              onChange={(e) => setCapability(e.target.value)}
              className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
            >
              {(activePolicy?.allowed_capabilities || []).map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="text-xs text-slate-500 block mb-1">Delegation Purpose</label>
            <input
              value={purpose}
              onChange={(e) => setPurpose(e.target.value)}
              className="w-full text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2"
            />
          </div>
        </div>
        <button
          onClick={() => createDelegMutation.mutate()}
          disabled={createDelegMutation.isPending || !activePolicy || purpose.trim().length < 5}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-medium text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-60"
        >
          <GitFork size={13} /> {createDelegMutation.isPending ? "Requesting..." : "Request Delegation"}
        </button>
      </GlassCard>

      {/* Delegation Graph */}
      <GlassCard className="p-5 space-y-3">
        <h3 className="font-semibold text-slate-900 dark:text-white">Delegation Graph</h3>
        {collabQ.isLoading ? (
          <CardSkeleton />
        ) : collabQ.isError ? (
          <ErrorState message="Could not load collaboration details." onRetry={collabQ.refetch} />
        ) : delegations.length === 0 ? (
          <EmptyState title="No delegations yet" description="Request a policy-validated delegation above." />
        ) : (
          <div className="space-y-2.5">
            {delegations.map((d) => (
              <div key={d.delegation_uid} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3.5 flex flex-wrap items-center justify-between gap-3">
                <div className="space-y-1">
                  <div className="flex items-center gap-2 text-xs font-semibold font-mono">
                    <span>{d.requesting_agent_key}</span>
                    <ArrowRight size={13} className="text-blue-500" />
                    <span>{d.target_agent_key}</span>
                    <span className="text-slate-400 font-normal">(depth {d.depth}/{d.max_depth})</span>
                  </div>
                  <p className="text-xs text-slate-600 dark:text-slate-300">{d.purpose}</p>
                  <p className="text-[11px] text-slate-400 font-mono">Capability: {d.requested_capability}</p>
                </div>
                <div className="flex items-center gap-2">
                  <StatusBadge label={d.status} tone={toneMap[d.status] || "info"} />
                  {d.status === "REQUESTED" && (
                    <>
                      <button
                        onClick={() => acceptMutation.mutate(d.delegation_uid)}
                        disabled={acceptMutation.isPending}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-medium text-white bg-emerald-600 hover:bg-emerald-700"
                      >
                        <Play size={12} /> Accept &amp; Run
                      </button>
                      <button
                        onClick={() => rejectMutation.mutate(d.delegation_uid)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-medium text-rose-600 border border-rose-200 hover:bg-rose-50"
                      >
                        <XCircle size={12} /> Reject
                      </button>
                    </>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </GlassCard>

      {/* Findings & Shared Context */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <GlassCard className="p-5 space-y-3">
          <h3 className="font-semibold text-slate-900 dark:text-white">Collaborative Findings ({findings.length})</h3>
          {findings.length === 0 ? (
            <EmptyState title="No collaborative findings yet" />
          ) : (
            <div className="space-y-2">
              {findings.map((f) => (
                <div key={f.finding_uid} className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 text-xs space-y-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono font-semibold">{f.originating_agent_key}</span>
                    <div className="flex gap-1.5">
                      <StatusBadge label={f.validation_status} tone={toneMap[f.validation_status] || "info"} />
                      <StatusBadge label={f.signal_direction} tone={f.severity === "high" || f.severity === "critical" ? "danger" : "info"} />
                    </div>
                  </div>
                  <p className="text-slate-600 dark:text-slate-300">{f.summary}</p>
                  {f.is_duplicate_evidence && (
                    <p className="text-[11px] text-amber-600">Duplicate evidence detected (not independent corroboration)</p>
                  )}
                </div>
              ))}
            </div>
          )}
        </GlassCard>

        <GlassCard className="p-5 space-y-3">
          <h3 className="font-semibold text-slate-900 dark:text-white">Shared Context Inspector ({contexts.length})</h3>
          {contexts.length === 0 ? (
            <EmptyState title="No shared contexts yet" />
          ) : (
            <div className="space-y-2 max-h-64 overflow-y-auto">
              {contexts.map((c) => (
                <div key={c.context_uid} className="rounded-lg border border-slate-200 dark:border-slate-800 p-3 text-xs space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-mono font-semibold">v{c.version} · {c.owner_agent_key}</span>
                    <span className="text-[11px] text-slate-400">{c.size_bytes} B · sanitized</span>
                  </div>
                  <p className="text-[11px] text-slate-500 font-mono truncate">{JSON.stringify(c.approved_facts)}</p>
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      </div>

      {/* Communication Timeline */}
      <GlassCard className="p-5 space-y-3">
        <h3 className="font-semibold text-slate-900 dark:text-white flex items-center gap-2">
          <MessageSquare size={15} className="text-purple-500" /> Agent Communication Timeline ({messages.length})
        </h3>
        {messages.length === 0 ? (
          <EmptyState title="No protocol messages yet" />
        ) : (
          <div className="space-y-2 max-h-72 overflow-y-auto">
            {messages.map((m) => (
              <div key={m.message_uid} className="flex items-start gap-2.5 text-xs border-b border-slate-100 dark:border-slate-800/70 pb-2">
                <CheckCircle2 size={13} className="text-purple-500 mt-0.5 shrink-0" />
                <div className="min-w-0">
                  <p className="font-mono">
                    <strong>{m.message_type}</strong> · {m.sender_agent_key} → {m.receiver_agent_key}
                    <span className="text-slate-400 ml-2">v{m.schema_version}</span>
                  </p>
                  <p className="text-[11px] text-slate-500 truncate">{JSON.stringify(m.payload)}</p>
                </div>
              </div>
            ))}
          </div>
        )}
      </GlassCard>
    </div>
  );
}
