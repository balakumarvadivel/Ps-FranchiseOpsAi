import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Eye, FileText, History, ShieldCheck } from "lucide-react";
import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { KPICard } from "../../components/common/KPICard";
import { EmptyState, ErrorState, CardSkeleton } from "../../components/common/States";
import { StatusBadge } from "../../components/common/StatusBadge";
import { decisionIntelligenceService } from "../../services/decisionIntelligenceService";

const TABS = [
  { id: "overview", label: "Overview", icon: ShieldCheck },
  { id: "explorer", label: "Explanation Explorer", icon: FileText },
  { id: "detail", label: "Explanation Detail", icon: Eye },
  { id: "history", label: "Decision History", icon: History },
];

const STATUS_TONE = {
  ACTIVE: "success",
  SUPPORTED: "success",
  PARTIALLY_SUPPORTED: "warning",
  NEEDS_REVIEW: "warning",
  INSUFFICIENT_EVIDENCE: "danger",
  STALE: "neutral",
};

export default function DecisionIntelligenceCenter() {
  const [activeTab, setActiveTab] = useState("overview");
  const [selectedId, setSelectedId] = useState(null);
  const [sourceFilter, setSourceFilter] = useState("");

  const overviewQuery = useQuery({
    queryKey: ["di-overview"],
    queryFn: () => decisionIntelligenceService.getOverview(),
  });
  const listQuery = useQuery({
    queryKey: ["di-list", sourceFilter],
    queryFn: () => decisionIntelligenceService.listExplanations(sourceFilter ? { source_module: sourceFilter } : {}),
  });

  const activeId = selectedId ?? listQuery.data?.[0]?.id ?? null;
  const detailQuery = useQuery({
    queryKey: ["di-detail", activeId],
    queryFn: () => decisionIntelligenceService.getExplanation(activeId),
    enabled: Boolean(activeId),
  });
  const versionsQuery = useQuery({
    queryKey: ["di-versions", activeId],
    queryFn: () => decisionIntelligenceService.getVersions(activeId),
    enabled: Boolean(activeId) && (activeTab === "detail" || activeTab === "history"),
  });
  const outcomesQuery = useQuery({
    queryKey: ["di-outcomes", activeId],
    queryFn: () => decisionIntelligenceService.getOutcomes(activeId),
    enabled: Boolean(activeId) && activeTab === "history",
  });

  const ov = overviewQuery.data || {};
  const expl = detailQuery.data;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Explainable Business Decision Intelligence"
        subtitle="Traceable evidence, explicit assumptions, defensible confidence, alternatives, and versioned decision history"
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

      {overviewQuery.isLoading && <CardSkeleton />}
      {overviewQuery.isError && <ErrorState message="Failed to load decision explanations." onRetry={() => overviewQuery.refetch()} />}

      {/* OVERVIEW */}
      {activeTab === "overview" && !overviewQuery.isLoading && !overviewQuery.isError && (
        <div className="space-y-6">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <KPICard label="Total Explanations" value={ov.total_explanations ?? 0} icon={FileText} color="#2563eb" aiNote="Grounded in real records" />
            <KPICard label="Supported" value={ov.supported ?? 0} icon={CheckCircle2} color="#16a34a" aiNote="Traceable provenance" />
            <KPICard label="Needs Review" value={ov.needs_review ?? 0} icon={AlertTriangle} color="#d97706" aiNote="Conflicts or warnings" />
            <KPICard label="Insufficient Evidence" value={ov.insufficient_evidence ?? 0} icon={ShieldCheck} color="#dc2626" aiNote="Explicitly flagged" />
          </div>

          <GlassCard className="p-5 overflow-x-auto">
            <h3 className="text-sm font-semibold mb-3">Source Module Explainability Coverage</h3>
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-slate-200 dark:border-slate-800 text-left text-xs uppercase text-slate-500">
                  <th className="py-2 pr-3">Source Module</th>
                  <th className="py-2 pr-3">Entity</th>
                  <th className="py-2 pr-3">Status</th>
                  <th className="py-2 pr-3">Alternatives</th>
                  <th className="py-2">Notes</th>
                </tr>
              </thead>
              <tbody>
                {(ov.coverage_matrix || []).map((c) => (
                  <tr key={c.source_module} className="border-b border-slate-100 dark:border-slate-800/60">
                    <td className="py-2 pr-3 font-mono text-xs">{c.source_module}</td>
                    <td className="py-2 pr-3 text-xs">{c.source_entity}</td>
                    <td className="py-2 pr-3"><StatusBadge label={c.status} tone={STATUS_TONE[c.status] || "neutral"} /></td>
                    <td className="py-2 pr-3 text-xs">{c.has_alternatives ? "Yes" : "None recorded"}</td>
                    <td className="py-2 text-xs text-slate-500">{c.notes}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </GlassCard>
        </div>
      )}

      {/* EXPLORER */}
      {activeTab === "explorer" && (
        <div className="space-y-4">
          <div className="flex flex-wrap gap-3 items-center">
            <select
              aria-label="Filter by source module"
              value={sourceFilter}
              onChange={(e) => setSourceFilter(e.target.value)}
              className="rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 text-sm"
            >
              <option value="">All sources</option>
              <option value="module7_recommendation">Module 7 Recommendations</option>
              <option value="module8_1_benchmark_finding">Module 8.1 Benchmark Findings</option>
              <option value="module8_2_optimization_run">Module 8.2 Optimization Runs</option>
              <option value="module8_3_strategic_plan">Module 8.3 Strategic Plans</option>
              <option value="module8_4_revenue_opportunity">Module 8.4 Revenue Opportunities</option>
            </select>
          </div>
          {(listQuery.data || []).length === 0 ? (
            <EmptyState title="No explanations generated yet" subtitle="Explanations are generated on demand from real M7 and M8.1–8.4 source records via the API." />
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
              {listQuery.data.map((item) => (
                <GlassCard key={item.id} className="p-4 space-y-2">
                  <div className="flex justify-between gap-2">
                    <span className="font-mono text-slate-500">{item.source_module}</span>
                    <StatusBadge label={item.coverage_status} tone={STATUS_TONE[item.coverage_status] || "neutral"} />
                  </div>
                  <div className="text-sm font-semibold">{item.title}</div>
                  <div className="text-slate-500">v{item.current_version} · Confidence: {item.confidence_json?.overall_label || "Not available"} · Quality: {item.quality_evaluation_json?.score_pct}%</div>
                  <button
                    onClick={() => { setSelectedId(item.id); setActiveTab("detail"); }}
                    className="rounded-lg bg-blue-600 px-3 py-1 text-white font-medium"
                  >
                    Inspect Explanation
                  </button>
                </GlassCard>
              ))}
            </div>
          )}
        </div>
      )}

      {/* DETAIL */}
      {activeTab === "detail" && (
        !expl ? (
          <EmptyState title="No explanation selected" subtitle="Select an explanation from the Explorer tab to inspect evidence, assumptions, and reasoning." />
        ) : (
          <div className="space-y-4 text-xs">
            <GlassCard className="p-5 space-y-2">
              <div className="flex flex-wrap justify-between gap-2">
                <div>
                  <h3 className="text-base font-semibold">{expl.title}</h3>
                  <div className="text-slate-500">{expl.source_entity}:{expl.source_record_id} · Version v{expl.current_version} · {expl.methodology_version}</div>
                </div>
                <StatusBadge label={expl.status} tone={STATUS_TONE[expl.status] || "neutral"} />
              </div>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3 pt-2">
                <div className="rounded-xl bg-slate-50 dark:bg-slate-800/50 p-3">
                  <div className="uppercase text-slate-500">Confidence ({expl.confidence_json?.methodology_version})</div>
                  <div className="font-bold text-sm">{expl.confidence_json?.overall_label || "Not available"}</div>
                  <div className="text-slate-500">Calibrated: {String(expl.confidence_json?.statistically_calibrated)}</div>
                </div>
                <div className="rounded-xl bg-slate-50 dark:bg-slate-800/50 p-3">
                  <div className="uppercase text-slate-500">Quality Evaluation</div>
                  <div className="font-bold text-sm">{expl.quality_evaluation_json?.score_pct}% ({expl.quality_evaluation_json?.passed_checks}/{expl.quality_evaluation_json?.total_checks})</div>
                </div>
                <div className="rounded-xl bg-amber-50 dark:bg-amber-500/10 p-3">
                  <div className="uppercase text-amber-700 dark:text-amber-300">Approval Required</div>
                  <div className="font-bold text-sm">{expl.approval_requirements_json?.required ? "Yes" : "Policy Check"}</div>
                </div>
              </div>
            </GlassCard>

            <GlassCard className="p-5 space-y-2">
              <h4 className="font-semibold text-sm">Traceable Evidence & Provenance</h4>
              {expl.evidence_json.length === 0 ? (
                <div className="text-slate-500">Insufficient evidence recorded in source.</div>
              ) : (
                expl.evidence_json.map((e) => (
                  <div key={e.evidence_id} className="rounded-lg border border-slate-200 dark:border-slate-800 p-2.5 flex justify-between gap-2">
                    <div>
                      <div className="font-medium">{e.metric}: {String(e.observed_value)}</div>
                      <div className="text-slate-500">{e.source_module} · {e.source_entity}:{e.source_record_id} · freshness: {e.data_freshness}</div>
                    </div>
                  </div>
                ))
              )}
            </GlassCard>

            <GlassCard className="p-5 space-y-2">
              <h4 className="font-semibold text-sm">9-Step Reproducible Reasoning Chain</h4>
              <ol className="list-decimal ml-4 space-y-1">
                {expl.reasoning_chain_json.map((r) => (
                  <li key={r.step}><strong className="capitalize">{r.stage.replaceAll("_", " ")}:</strong> {r.text}</li>
                ))}
              </ol>
            </GlassCard>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <GlassCard className="p-4 space-y-1">
                <h4 className="font-semibold text-sm">Assumptions & Limitations</h4>
                <ul className="list-disc ml-4">{expl.assumptions_json.map((a, i) => <li key={i}>{a}</li>)}</ul>
                <ul className="list-disc ml-4 text-amber-700 dark:text-amber-300">{expl.limitations_json.map((l, i) => <li key={i}>{l}</li>)}</ul>
              </GlassCard>
              <GlassCard className="p-4 space-y-1">
                <h4 className="font-semibold text-sm">Alternatives Considered</h4>
                {expl.alternatives_json.length === 0 ? (
                  <div className="text-slate-500">No alternative comparison was recorded in the source record.</div>
                ) : (
                  expl.alternatives_json.map((a, i) => (
                    <div key={i} className="border-b border-slate-100 dark:border-slate-800 py-1">
                      <strong>{a.title}</strong> — score {a.weighted_score ?? "N/A"}, compliant: {String(a.hard_constraints_passed)}
                    </div>
                  ))
                )}
              </GlassCard>
            </div>
          </div>
        )
      )}

      {/* HISTORY */}
      {activeTab === "history" && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
          <GlassCard className="p-4 space-y-2">
            <h4 className="font-semibold text-sm">Immutable Explanation Versions</h4>
            {(versionsQuery.data || []).length === 0 ? (
              <div className="text-slate-500">No versions available.</div>
            ) : (
              versionsQuery.data.map((v) => (
                <div key={v.id} className="rounded-lg border border-slate-200 dark:border-slate-800 p-2">
                  <strong>Version v{v.version_number}</strong> — {v.change_reason}
                </div>
              ))
            )}
          </GlassCard>
          <GlassCard className="p-4 space-y-2">
            <h4 className="font-semibold text-sm">Recorded Decision Outcomes</h4>
            {(outcomesQuery.data || []).length === 0 ? (
              <div className="text-slate-500">No decision outcomes recorded yet.</div>
            ) : (
              outcomesQuery.data.map((o) => (
                <div key={o.id} className="rounded-lg border border-slate-200 dark:border-slate-800 p-2">
                  <strong>{o.decision_status}</strong> (v{o.explanation_version}) by {o.actor_email} ({o.actor_role}) — {o.reason || "No comment"}
                </div>
              ))
            )}
          </GlassCard>
        </div>
      )}
    </div>
  );
}
