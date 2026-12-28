import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, AlertTriangle, CheckCircle2, History, Play, ShieldAlert, ShieldCheck } from "lucide-react";
import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { KPICard } from "../../components/common/KPICard";
import { EmptyState, ErrorState, CardSkeleton } from "../../components/common/States";
import { StatusBadge } from "../../components/common/StatusBadge";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { enterpriseGovernanceService } from "../../services/enterpriseGovernanceService";

const TABS = [
  { id: "overview", label: "Enterprise Overview", icon: ShieldCheck },
  { id: "scorecard", label: "Optimization Scorecard", icon: Activity },
  { id: "policies", label: "Policy Center", icon: CheckCircle2 },
  { id: "issues", label: "Governance Issues", icon: ShieldAlert },
  { id: "history", label: "Evaluation History", icon: History },
];

const TONE = {
  PASS: "success",
  COMPLIANT: "success",
  AVAILABLE: "success",
  RESOLVED: "success",
  WARNING: "warning",
  ACKNOWLEDGED: "warning",
  PARTIAL_DATA: "warning",
  INSUFFICIENT_DATA: "neutral",
  BLOCKED: "danger",
  OPEN: "danger",
  ACCEPTED_RISK: "info",
};

export default function EnterpriseGovernanceCenter() {
  const { user } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const canManageIssues = ["admin", "regional_manager"].includes(user?.role);
  const isAdmin = user?.role === "admin";

  const [activeTab, setActiveTab] = useState("overview");

  const runsQuery = useQuery({
    queryKey: ["eg-runs"],
    queryFn: () => enterpriseGovernanceService.listRuns({ limit: 25 }),
  });
  const policiesQuery = useQuery({
    queryKey: ["eg-policies"],
    queryFn: () => enterpriseGovernanceService.listPolicies(),
  });
  const issuesQuery = useQuery({
    queryKey: ["eg-issues"],
    queryFn: () => enterpriseGovernanceService.listIssues({ limit: 50 }),
  });

  const runEvalMutation = useMutation({
    mutationFn: () => enterpriseGovernanceService.createRun({}),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["eg-runs"] });
      qc.invalidateQueries({ queryKey: ["eg-issues"] });
      toast.success("Enterprise governance evaluation completed.");
    },
  });

  const ackMutation = useMutation({
    mutationFn: (issueId) =>
      enterpriseGovernanceService.acknowledgeIssue(issueId, { reason: "Acknowledged in Enterprise Governance Center." }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["eg-issues"] });
      toast.success("Governance issue acknowledged.");
    },
  });

  const resolveMutation = useMutation({
    mutationFn: (issueId) =>
      enterpriseGovernanceService.resolveIssue(issueId, { reason: "Resolved after review and verification." }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["eg-issues"] });
      toast.success("Governance issue resolved.");
    },
  });

  const acceptRiskMutation = useMutation({
    mutationFn: (issueId) =>
      enterpriseGovernanceService.acceptRisk(issueId, { reason: "Risk formally accepted by admin." }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["eg-issues"] });
      toast.success("Risk acceptance recorded and audited.");
    },
  });

  const latest = runsQuery.data?.[0] ?? null;
  const pSummary = latest?.policy_summary_json || {};
  const dims = latest?.scorecard_json?.dimensions || {};

  return (
    <div className="space-y-6">
      <PageHeader
        title="Enterprise Governance & Evaluation"
        subtitle="Unified policy engine, dimension scorecard, issue register, and observational monitoring across Modules 7 and 8.1–8.5"
        actions={
          <button
            onClick={() => runEvalMutation.mutate()}
            disabled={runEvalMutation.isPending}
            className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-blue-600 to-purple-600 px-4 py-2 text-sm font-medium text-white shadow-md hover:opacity-95 disabled:opacity-60"
          >
            <Play size={15} />
            {runEvalMutation.isPending ? "Evaluating..." : "Run Evaluation"}
          </button>
        }
      />

      <div className="flex flex-wrap gap-2 border-b border-slate-200 dark:border-slate-800 pb-2">
        {TABS.map((t) => {
          const Icon = t.icon;
          const active = activeTab === t.id;
          return (
            <button
              key={t.id}
              onClick={() => setActiveTab(t.id)}
              className={`inline-flex items-center gap-2 rounded-xl px-3.5 py-2 text-sm font-medium transition ${
                active ? "bg-blue-600 text-white shadow-sm" : "text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              }`}
            >
              <Icon size={15} /> {t.label}
            </button>
          );
        })}
      </div>

      {runsQuery.isLoading && <CardSkeleton />}
      {runsQuery.isError && <ErrorState message="Failed to load governance runs." onRetry={() => runsQuery.refetch()} />}

      {/* OVERVIEW */}
      {activeTab === "overview" && !runsQuery.isLoading && !runsQuery.isError && (
        <div className="space-y-6">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <KPICard label="Policies Passed" value={pSummary.PASS ?? 0} icon={CheckCircle2} color="#16a34a" aiNote="Missing data ≠ pass" />
            <KPICard label="Blocked Policies" value={pSummary.BLOCKED ?? 0} icon={ShieldAlert} color="#dc2626" aiNote="Never hidden by score" />
            <KPICard label="Warnings" value={pSummary.WARNING ?? 0} icon={AlertTriangle} color="#d97706" aiNote="Requires review" />
            <KPICard label="Insufficient Data" value={pSummary.INSUFFICIENT_DATA ?? 0} icon={Activity} color="#64748b" aiNote="Explicitly disclosed" />
          </div>
          {!latest ? (
            <EmptyState title="No governance evaluation runs yet" subtitle="Click 'Run Evaluation' to assess policies, predictive quality, explainability, and governance issues." />
          ) : (
            <GlassCard className="p-5 space-y-2 text-xs">
              <h3 className="text-sm font-semibold">Latest Policy Evaluations ({latest.run_uid})</h3>
              <div className="space-y-2">
                {latest.policy_results_json.map((r) => (
                  <div key={r.evaluation_uid} className="rounded-lg border border-slate-200 dark:border-slate-800 p-2.5 flex flex-wrap justify-between gap-2">
                    <div>
                      <div className="font-mono font-semibold">{r.policy_key} (v{r.policy_version})</div>
                      <div className="text-slate-500">{r.explanation}</div>
                    </div>
                    <StatusBadge label={r.status} tone={TONE[r.status] || "neutral"} />
                  </div>
                ))}
              </div>
            </GlassCard>
          )}
        </div>
      )}

      {/* SCORECARD */}
      {activeTab === "scorecard" && (
        <div className="space-y-4 text-xs">
          {!latest ? (
            <EmptyState title="No scorecard available" subtitle="Run a governance evaluation to populate dimension metrics." />
          ) : (
            <>
              <GlassCard className="p-3 border-amber-200 dark:border-amber-500/30 text-amber-800 dark:text-amber-200">
                {latest.scorecard_json?.composite_note}
              </GlassCard>
              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                {Object.entries(dims).map(([key, val]) => (
                  <GlassCard key={key} className="p-4 space-y-1.5">
                    <div className="flex justify-between items-center gap-2">
                      <span className="font-semibold capitalize">{key.replaceAll("_", " ")}</span>
                      <StatusBadge label={val.status} tone={TONE[val.status] || "neutral"} />
                    </div>
                    <pre className="whitespace-pre-wrap text-[11px] text-slate-600 dark:text-slate-300">{JSON.stringify(val, null, 1)}</pre>
                  </GlassCard>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      {/* POLICIES */}
      {activeTab === "policies" && (
        <GlassCard className="p-5 overflow-x-auto text-xs">
          <h3 className="text-sm font-semibold mb-3">Enterprise Governance Policy Catalog</h3>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-slate-200 dark:border-slate-800 text-left text-xs uppercase text-slate-500">
                <th className="py-2 pr-3">Key</th>
                <th className="py-2 pr-3">Category</th>
                <th className="py-2 pr-3">Ver</th>
                <th className="py-2 pr-3">Blocking</th>
                <th className="py-2">Description</th>
              </tr>
            </thead>
            <tbody>
              {(policiesQuery.data || []).map((p) => (
                <tr key={p.id} className="border-b border-slate-100 dark:border-slate-800/60">
                  <td className="py-2 pr-3 font-mono text-xs">{p.policy_key}</td>
                  <td className="py-2 pr-3 capitalize">{p.category}</td>
                  <td className="py-2 pr-3">v{p.current_version}</td>
                  <td className="py-2 pr-3">{p.is_blocking ? "Yes" : "No"}</td>
                  <td className="py-2 text-xs text-slate-500">{p.description}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </GlassCard>
      )}

      {/* ISSUES */}
      {activeTab === "issues" && (
        <GlassCard className="p-5 space-y-3 text-xs">
          <h3 className="text-sm font-semibold">Governance Issue Register</h3>
          {(issuesQuery.data || []).length === 0 ? (
            <EmptyState title="No governance issues recorded" subtitle="Issues detected during evaluation appear here with deduplication and append-only history." />
          ) : (
            <div className="space-y-2">
              {issuesQuery.data.map((iss) => (
                <div key={iss.id} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 flex flex-wrap justify-between gap-3">
                  <div className="space-y-1">
                    <div className="font-semibold text-sm">{iss.title}</div>
                    <div className="text-slate-500">{iss.source_module} · {iss.category} · {iss.severity}</div>
                    <div>{iss.remediation}</div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge label={iss.status} tone={TONE[iss.status] || "neutral"} />
                    {canManageIssues && iss.status === "OPEN" && (
                      <button onClick={() => ackMutation.mutate(iss.id)} className="rounded-lg bg-amber-600 px-2.5 py-1 text-white">Acknowledge</button>
                    )}
                    {canManageIssues && ["OPEN", "ACKNOWLEDGED", "IN_PROGRESS"].includes(iss.status) && (
                      <button onClick={() => resolveMutation.mutate(iss.id)} className="rounded-lg bg-emerald-600 px-2.5 py-1 text-white">Resolve</button>
                    )}
                    {isAdmin && ["OPEN", "ACKNOWLEDGED", "IN_PROGRESS"].includes(iss.status) && (
                      <button onClick={() => acceptRiskMutation.mutate(iss.id)} className="rounded-lg bg-slate-700 px-2.5 py-1 text-white">Accept Risk</button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      )}

      {/* HISTORY */}
      {activeTab === "history" && (
        <GlassCard className="p-5 space-y-2 text-xs">
          <h3 className="text-sm font-semibold">Immutable Evaluation Run History</h3>
          {(runsQuery.data || []).length === 0 ? (
            <EmptyState title="No runs yet" subtitle="Run evaluations to build an immutable governance history." />
          ) : (
            runsQuery.data.map((r) => (
              <div key={r.id} className="rounded-lg border border-slate-200 dark:border-slate-800 p-2.5 flex justify-between gap-2">
                <div>
                  <div className="font-semibold">{r.title}</div>
                  <div className="text-slate-500">{r.run_uid} · {r.methodology_version} · Scope: {r.scope_type}</div>
                </div>
                <div className="font-mono">P:{r.policy_summary_json?.PASS ?? 0} W:{r.policy_summary_json?.WARNING ?? 0} B:{r.policy_summary_json?.BLOCKED ?? 0} I:{r.policy_summary_json?.INSUFFICIENT_DATA ?? 0}</div>
              </div>
            ))
          )}
        </GlassCard>
      )}
    </div>
  );
}
