import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  Bot,
  CheckCircle2,
  Compass,
  GitMerge,
  LayoutGrid,
  Play,
  ShieldCheck,
  Sliders,
} from "lucide-react";
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
} from "recharts";
import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { KPICard } from "../../components/common/KPICard";
import { EmptyState, ErrorState, CardSkeleton } from "../../components/common/States";
import { StatusBadge } from "../../components/common/StatusBadge";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { strategicPlanningService } from "../../services/strategicPlanningService";
import { outletService } from "../../services/outletService";

const TABS = [
  { id: "overview", label: "Strategic Overview", icon: LayoutGrid },
  { id: "workspace", label: "Planning Workspace", icon: Compass },
  { id: "collaboration", label: "Agent Collaboration", icon: Bot },
  { id: "comparison", label: "Strategy Comparison", icon: GitMerge },
  { id: "scenarios", label: "Scenario Analysis", icon: Sliders },
  { id: "governance", label: "Approval & Governance", icon: ShieldCheck },
];

const STATUS_TONE = {
  COMPLETED: "success",
  APPROVED: "success",
  AVAILABLE: "success",
  PARTIAL: "warning",
  UNDER_REVIEW: "warning",
  DETECTED: "warning",
  NEEDS_HUMAN_REVIEW: "danger",
  REJECTED: "danger",
  FAILED: "danger",
  EXPIRED: "neutral",
  UNAVAILABLE: "neutral",
  DRAFT: "info",
  RESOLVED: "success",
};

export default function StrategicPlanningCenter() {
  const { user } = useAuth();
  const toast = useToast();
  const qc = useQueryClient();
  const canGovern = ["admin", "regional_manager"].includes(user?.role);

  const [activeTab, setActiveTab] = useState("overview");
  const [selectedRunId, setSelectedRunId] = useState(null);
  const [objectiveType, setObjectiveType] = useState("balanced");
  const [objectiveText, setObjectiveText] = useState(
    "Coordinate multi-agent revenue recovery, inventory readiness, and workforce capacity across authorized outlets."
  );
  const [horizonDays, setHorizonDays] = useState(30);
  const [selectedOutletId, setSelectedOutletId] = useState("");
  const [scenarioResult, setScenarioResult] = useState(null);
  const [wfDelta, setWfDelta] = useState(1);
  const [invDelta, setInvDelta] = useState(10);

  const runsQuery = useQuery({
    queryKey: ["sp-runs"],
    queryFn: () => strategicPlanningService.listRuns({ limit: 25 }),
  });
  const plansQuery = useQuery({
    queryKey: ["sp-plans"],
    queryFn: () => strategicPlanningService.listPlans({ limit: 50 }),
  });
  const outletsQuery = useQuery({
    queryKey: ["sp-outlets"],
    queryFn: () => outletService.list(),
  });

  const activeRunId = selectedRunId ?? runsQuery.data?.[0]?.id ?? null;
  const activeOutletId = selectedOutletId ? Number(selectedOutletId) : outletsQuery.data?.[0]?.id ?? null;

  const contribsQuery = useQuery({
    queryKey: ["sp-contribs", activeRunId],
    queryFn: () => strategicPlanningService.getContributions(activeRunId),
    enabled: Boolean(activeRunId) && (activeTab === "collaboration" || activeTab === "workspace"),
  });
  const conflictsQuery = useQuery({
    queryKey: ["sp-conflicts", activeRunId],
    queryFn: () => strategicPlanningService.getConflicts(activeRunId),
    enabled: Boolean(activeRunId) && (activeTab === "collaboration" || activeTab === "overview"),
  });
  const strategiesQuery = useQuery({
    queryKey: ["sp-strategies", activeRunId],
    queryFn: () => strategicPlanningService.getStrategies(activeRunId),
    enabled: Boolean(activeRunId) && (activeTab === "comparison" || activeTab === "overview"),
  });

  const createRunMutation = useMutation({
    mutationFn: () =>
      strategicPlanningService.createRun({
        objective_type: objectiveType,
        objective_text: objectiveText,
        horizon_days: horizonDays,
        lookback_days: 30,
        outlet_ids: selectedOutletId ? [Number(selectedOutletId)] : undefined,
      }),
    onSuccess: (run) => {
      setSelectedRunId(run.id);
      qc.invalidateQueries({ queryKey: ["sp-runs"] });
      qc.invalidateQueries({ queryKey: ["sp-plans"] });
      qc.invalidateQueries({ queryKey: ["sp-contribs"] });
      qc.invalidateQueries({ queryKey: ["sp-conflicts"] });
      qc.invalidateQueries({ queryKey: ["sp-strategies"] });
      toast.success(`Strategic planning run completed (${run.status}).`);
    },
  });

  const resolveConflictMutation = useMutation({
    mutationFn: (conflictId) =>
      strategicPlanningService.resolveConflict(conflictId, {
        resolution_method: "sequence_initiatives",
        final_resolution: "Sequenced operational stabilization ahead of expansion initiatives after review.",
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sp-conflicts", activeRunId] });
      toast.success("Conflict resolved and audited.");
    },
  });

  const submitPlanMutation = useMutation({
    mutationFn: (planId) => strategicPlanningService.submitPlan(planId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["sp-plans"] });
      qc.invalidateQueries({ queryKey: ["sp-strategies", activeRunId] });
      toast.success("Strategic plan submitted to Module 7 Approval Inbox.");
    },
  });

  const decidePlanMutation = useMutation({
    mutationFn: ({ planId, decision, comments }) =>
      strategicPlanningService.decidePlan(planId, { decision, comments }),
    onSuccess: (_, vars) => {
      qc.invalidateQueries({ queryKey: ["sp-plans"] });
      qc.invalidateQueries({ queryKey: ["sp-strategies", activeRunId] });
      toast.success(`Plan ${vars.decision} via approval workflow.`);
    },
  });

  const scenarioMutation = useMutation({
    mutationFn: () => {
      if (!activeOutletId) throw new Error("Select an outlet first");
      return strategicPlanningService.compareScenarios({
        outlet_id: activeOutletId,
        workforce_headcount_delta: Number(wfDelta),
        workforce_attendance_target_pct: 90,
        inventory_stock_adj_qty: Number(invDelta),
        inventory_reorder_delta_pct: 0,
      });
    },
    onSuccess: (data) => {
      setScenarioResult(data);
      toast.success("Simulation-only comparison completed (zero production data modified).");
    },
  });

  const activeRun = runsQuery.data?.find((r) => r.id === activeRunId) ?? null;
  const allPlans = plansQuery.data || [];
  const awaitingCount = allPlans.filter((p) => p.status === "UNDER_REVIEW").length;
  const approvedCount = allPlans.filter((p) => p.status === "APPROVED" || p.status === "COMPLETED").length;

  const strategyChartData = useMemo(
    () =>
      (strategiesQuery.data || []).map((p) => ({
        name: p.strategy_key.replaceAll("_", " "),
        Score: p.weighted_score ?? 0,
        Compliant: p.hard_constraints_passed ? 100 : 0,
      })),
    [strategiesQuery.data]
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Multi-Agent Strategic Planning"
        subtitle="Constraint-aware, conflict-checked strategies coordinated across existing specialized agents with mandatory human approval"
        actions={
          <button
            onClick={() => createRunMutation.mutate()}
            disabled={createRunMutation.isPending}
            className="inline-flex items-center gap-2 rounded-xl bg-gradient-to-r from-blue-600 to-purple-600 px-4 py-2 text-sm font-medium text-white shadow-md hover:opacity-95 disabled:opacity-60"
          >
            <Play size={15} />
            {createRunMutation.isPending ? "Coordinating..." : "Run Strategic Plan"}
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
                active
                  ? "bg-blue-600 text-white shadow-sm"
                  : "text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
              }`}
            >
              <Icon size={15} /> {t.label}
            </button>
          );
        })}
      </div>

      {runsQuery.isLoading && <CardSkeleton />}
      {runsQuery.isError && <ErrorState message="Failed to load strategic planning runs." onRetry={() => runsQuery.refetch()} />}

      {/* 1. OVERVIEW */}
      {activeTab === "overview" && !runsQuery.isLoading && !runsQuery.isError && (
        <div className="space-y-6">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <KPICard label="Planning Runs" value={runsQuery.data?.length ?? 0} icon={Compass} color="#2563eb" aiNote="Coordinated sessions" />
            <KPICard label="Awaiting Approval" value={awaitingCount} icon={AlertTriangle} color="#d97706" aiNote="Module 7 Approval Inbox" />
            <KPICard label="Approved Plans" value={approvedCount} icon={CheckCircle2} color="#16a34a" aiNote="Approval ≠ execution" />
            <KPICard label="Open Conflicts" value={(conflictsQuery.data || []).filter((c) => c.status !== "RESOLVED").length} icon={Bot} color="#dc2626" aiNote="Explicitly surfaced" />
          </div>

          {!activeRun ? (
            <EmptyState
              title="No strategic planning runs yet"
              subtitle="Click 'Run Strategic Plan' to coordinate registered agents, detect conflicts, enforce hard constraints, and rank candidate strategies."
            />
          ) : (
            <GlassCard className="p-5 space-y-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold">{activeRun.title}</h3>
                  <p className="text-slate-500">{activeRun.objective_text}</p>
                </div>
                <StatusBadge label={activeRun.status} tone={STATUS_TONE[activeRun.status] || "neutral"} />
              </div>
              <div className="rounded-xl bg-amber-50 dark:bg-amber-500/10 p-3 text-amber-800 dark:text-amber-200">
                <ul className="list-disc ml-4 space-y-0.5">
                  {(activeRun.limitations_json || []).map((l, i) => <li key={i}>{l}</li>)}
                </ul>
              </div>
            </GlassCard>
          )}
        </div>
      )}

      {/* 2. PLANNING WORKSPACE */}
      {activeTab === "workspace" && (
        <GlassCard className="p-5 space-y-4">
          <h3 className="text-sm font-semibold">Create Strategic Planning Run</h3>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <select
              aria-label="Strategic objective type"
              value={objectiveType}
              onChange={(e) => setObjectiveType(e.target.value)}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm"
            >
              <option value="balanced">Balanced Multi-Objective</option>
              <option value="revenue_recovery">Revenue Recovery</option>
              <option value="operational_efficiency">Operational Efficiency</option>
              <option value="inventory_workforce_alignment">Inventory & Workforce Alignment</option>
              <option value="marketing_strategy">Marketing Strategy</option>
              <option value="cross_outlet_improvement">Cross-Outlet Improvement</option>
              <option value="risk_reduction">Risk Reduction</option>
            </select>
            <select
              aria-label="Horizon days"
              value={horizonDays}
              onChange={(e) => setHorizonDays(Number(e.target.value))}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm"
            >
              <option value={14}>14-day horizon</option>
              <option value={30}>30-day horizon</option>
              <option value={60}>60-day horizon</option>
              <option value={90}>90-day horizon</option>
            </select>
            <select
              aria-label="Target outlet"
              value={selectedOutletId}
              onChange={(e) => setSelectedOutletId(e.target.value)}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm"
            >
              <option value="">All authorized outlets</option>
              {(outletsQuery.data || []).map((o) => (
                <option key={o.id} value={o.id}>{o.name} ({o.code})</option>
              ))}
            </select>
          </div>
          <textarea
            value={objectiveText}
            onChange={(e) => setObjectiveText(e.target.value)}
            rows={2}
            className="w-full rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm"
          />
          <div className="flex items-center justify-between flex-wrap gap-2 text-xs text-slate-500">
            <span>Participating agents: {(activeRun?.participating_agents_json || ["outlet_performance", "inventory", "workforce", "marketing", "audit", "intelligence_orchestrator"]).join(", ")}</span>
            <button
              onClick={() => createRunMutation.mutate()}
              disabled={createRunMutation.isPending}
              className="rounded-xl bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
            >
              {createRunMutation.isPending ? "Running..." : "Execute Planning Run"}
            </button>
          </div>
        </GlassCard>
      )}

      {/* 3. AGENT COLLABORATION */}
      {activeTab === "collaboration" && (
        <div className="space-y-4">
          <GlassCard className="p-5 space-y-3">
            <h3 className="text-sm font-semibold">Participating Agent Contributions</h3>
            {contribsQuery.isLoading ? (
              <CardSkeleton />
            ) : (contribsQuery.data || []).length === 0 ? (
              <EmptyState title="No contributions yet" subtitle="Run a strategic plan to collect real domain agent outputs." />
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                {contribsQuery.data.map((c) => (
                  <div key={c.id} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold">{c.agent_key}</span>
                      <StatusBadge label={c.status} tone={STATUS_TONE[c.status] || "neutral"} />
                    </div>
                    <p className="text-slate-600 dark:text-slate-300">{c.summary}</p>
                    <div className="text-slate-500">Direction: {c.signal_direction} · Confidence: {c.confidence ?? "N/A"}</div>
                  </div>
                ))}
              </div>
            )}
          </GlassCard>

          <GlassCard className="p-5 space-y-3">
            <h3 className="text-sm font-semibold">Detected Inter-Agent Conflicts</h3>
            {(conflictsQuery.data || []).length === 0 ? (
              <EmptyState title="No conflicts detected" subtitle="All agent signals are aligned or no planning run has been executed." />
            ) : (
              <div className="space-y-2 text-xs">
                {conflictsQuery.data.map((cf) => (
                  <div key={cf.id} className="rounded-xl bg-rose-50/60 dark:bg-rose-500/10 border border-rose-200 dark:border-rose-500/30 p-3 flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1">
                      <div className="font-semibold text-sm">{cf.title}</div>
                      <div className="text-slate-600 dark:text-slate-300">{cf.description}</div>
                      <div className="text-slate-500">Category: {cf.conflict_category} · Severity: {cf.severity} · Agents: {cf.involved_agents_json.join(", ")}</div>
                    </div>
                    <div className="flex items-center gap-2">
                      <StatusBadge label={cf.status} tone={STATUS_TONE[cf.status] || "neutral"} />
                      {canGovern && cf.status !== "RESOLVED" && (
                        <button
                          onClick={() => resolveConflictMutation.mutate(cf.id)}
                          disabled={resolveConflictMutation.isPending}
                          className="rounded-lg bg-blue-600 px-2.5 py-1 text-white font-medium"
                        >
                          Resolve
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </GlassCard>
        </div>
      )}

      {/* 4. STRATEGY COMPARISON */}
      {activeTab === "comparison" && (
        <div className="space-y-4">
          {strategyChartData.length > 0 && (
            <GlassCard className="p-5">
              <h3 className="text-sm font-semibold mb-3">Candidate Strategy Weighted Score vs Constraint Compliance</h3>
              <div className="h-64">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={strategyChartData}>
                    <CartesianGrid strokeDasharray="3 3" opacity={0.2} />
                    <XAxis dataKey="name" tick={{ fontSize: 11 }} />
                    <YAxis domain={[0, 100]} tick={{ fontSize: 11 }} />
                    <Tooltip />
                    <Legend />
                    <Bar dataKey="Score" fill="#2563eb" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="Compliant" fill="#16a34a" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </GlassCard>
          )}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {(strategiesQuery.data || []).map((p) => (
              <GlassCard key={p.id} className="p-4 space-y-2 text-xs">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-sm">{p.title}</span>
                  <StatusBadge label={p.is_selected ? "SELECTED" : p.hard_constraints_passed ? "COMPLIANT" : "BLOCKED"} tone={p.is_selected ? "success" : p.hard_constraints_passed ? "info" : "danger"} />
                </div>
                <p className="text-slate-600 dark:text-slate-300">{p.summary}</p>
                <div className="text-slate-500">Rank #{p.rank} · Weighted Score: <strong>{p.weighted_score ?? "N/A"}</strong> · Confidence: {p.confidence_level} · Risk: {p.operational_risk_level}</div>
                {p.constraint_violations_json.length > 0 && (
                  <div className="text-rose-600 dark:text-rose-400">Violations: {p.constraint_violations_json.join(" | ")}</div>
                )}
                <div className="text-slate-500">Unknowns: {p.unknown_constraints_json.join(", ")}</div>
                {p.status === "DRAFT" && (
                  <button
                    onClick={() => submitPlanMutation.mutate(p.id)}
                    disabled={submitPlanMutation.isPending}
                    className="mt-1 rounded-lg bg-blue-600 px-3 py-1.5 text-white font-medium"
                  >
                    Submit for Approval
                  </button>
                )}
              </GlassCard>
            ))}
          </div>
        </div>
      )}

      {/* 5. SCENARIO ANALYSIS */}
      {activeTab === "scenarios" && (
        <div className="space-y-4">
          <GlassCard className="p-5 space-y-4">
            <div className="text-xs rounded-xl bg-blue-50 dark:bg-blue-500/10 text-blue-700 dark:text-blue-200 px-3 py-2">
              Simulation-only comparison — reuses Module 8.2 <code>scenario_simulations</code> (<code>is_simulation_only=true</code>). Zero production mutations.
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <select value={activeOutletId ?? ""} onChange={(e) => setSelectedOutletId(e.target.value)} className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm">
                {(outletsQuery.data || []).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
              </select>
              <input type="number" value={wfDelta} onChange={(e) => setWfDelta(e.target.value)} placeholder="Headcount Δ" className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm" />
              <input type="number" value={invDelta} onChange={(e) => setInvDelta(e.target.value)} placeholder="Inventory adj qty" className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm" />
            </div>
            <button
              onClick={() => scenarioMutation.mutate()}
              disabled={scenarioMutation.isPending || !activeOutletId}
              className="rounded-xl bg-blue-600 px-4 py-2 text-sm font-medium text-white"
            >
              {scenarioMutation.isPending ? "Simulating..." : "Compare Isolated Scenarios"}
            </button>
          </GlassCard>
          {scenarioResult && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
              {scenarioResult.scenarios.map((s) => (
                <GlassCard key={s.id} className="p-4 space-y-2">
                  <div className="flex justify-between">
                    <span className="font-semibold">{s.scenario_type}</span>
                    <StatusBadge label="SIMULATION ONLY" tone="info" />
                  </div>
                  <pre className="whitespace-pre-wrap rounded-lg bg-slate-50 dark:bg-slate-800/50 p-2">{JSON.stringify({ baseline: s.baseline_metrics, scenario: s.scenario_metrics }, null, 1)}</pre>
                  <p className="text-slate-500">{s.uncertainty_note}</p>
                </GlassCard>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 6. APPROVAL & GOVERNANCE */}
      {activeTab === "governance" && (
        <GlassCard className="p-5 space-y-3 text-xs">
          <h3 className="text-sm font-semibold">Strategic Plans Lifecycle & Human Approval</h3>
          {allPlans.length === 0 ? (
            <EmptyState title="No strategic plans recorded" subtitle="Generate a strategic plan to initiate human approval review." />
          ) : (
            <div className="space-y-2">
              {allPlans.map((p) => (
                <div key={p.id} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3 flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="font-semibold text-sm">{p.title}</div>
                    <div className="text-slate-500">Status: {p.status} · Score: {p.weighted_score ?? "N/A"} · Approval ID: {p.approval_request_id ?? "none"}</div>
                  </div>
                  <div className="flex items-center gap-2">
                    <StatusBadge label={p.status} tone={STATUS_TONE[p.status] || "neutral"} />
                    {canGovern && p.status === "UNDER_REVIEW" && (
                      <>
                        <button
                          onClick={() => decidePlanMutation.mutate({ planId: p.id, decision: "approved", comments: "Approved via Strategic Planning Center." })}
                          className="rounded-lg bg-emerald-600 px-2.5 py-1 text-white font-medium"
                        >
                          Approve
                        </button>
                        <button
                          onClick={() => decidePlanMutation.mutate({ planId: p.id, decision: "rejected", comments: "Requires updated constraints." })}
                          className="rounded-lg bg-rose-600 px-2.5 py-1 text-white font-medium"
                        >
                          Reject
                        </button>
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      )}
    </div>
  );
}
