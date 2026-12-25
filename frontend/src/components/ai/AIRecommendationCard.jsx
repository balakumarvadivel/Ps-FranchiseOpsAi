import { Sparkles, Eye, PlayCircle, AlertCircle } from "lucide-react";
import { StatusBadge } from "../common/StatusBadge";
import { priorityTone } from "../../utils/formatters";

const RISK_LABEL = {
  low_risk_auto_eligible: "low risk",
  approval_required: "approval required",
  blocked_no_auto: "manual only",
};

export function AIRecommendationCard({ rec, onStatusChange, onInspect, onProposeAction, selected = false }) {
  const impact = rec.expected_impact || rec.impact;
  const riskLabel = RISK_LABEL[rec.risk_class] || rec.risk_class?.replace(/_/g, " ");

  return (
    <div
      className={`rounded-xl border p-3.5 transition-all ${
        selected
          ? "border-blue-400 bg-blue-50/40 dark:bg-blue-500/10"
          : "border-slate-200 dark:border-slate-800 bg-white/50 dark:bg-slate-900/50"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-start gap-3 min-w-0">
          <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-blue-50 to-purple-50 dark:from-blue-500/10 dark:to-purple-500/10 flex items-center justify-center shrink-0">
            <Sparkles size={14} className="text-blue-600 dark:text-blue-400" />
          </div>
          <div className="min-w-0">
            <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{rec.title}</p>
            {rec.description && <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">{rec.description}</p>}
            <div className="flex flex-wrap items-center gap-2 mt-1.5 text-[11px] text-slate-400">
              {rec.category && (
                <span className="capitalize px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300">
                  {rec.category}
                </span>
              )}
              {rec.source_agent && (
                <span className="font-mono px-1.5 py-0.5 rounded bg-blue-50 dark:bg-blue-500/10 text-blue-600 dark:text-blue-300">
                  {rec.source_agent}
                </span>
              )}
              {rec.source_execution_id != null && <span>exec #{rec.source_execution_id}</span>}
              {riskLabel && (
                <span className="inline-flex items-center gap-0.5 capitalize text-amber-600 dark:text-amber-400">
                  <AlertCircle size={10} /> {riskLabel}
                </span>
              )}
              {rec.outlet_id != null && <span>outlet #{rec.outlet_id}</span>}
              {impact && <span>Impact: {impact}</span>}
              {rec.estimated_cost != null && (
                <span>Est. cost: INR {Number(rec.estimated_cost).toLocaleString("en-IN")}</span>
              )}
              {rec.confidence != null && <span>Confidence: {Math.round(Number(rec.confidence))}%</span>}
              {rec.recommended_action_type && (
                <span className="font-mono text-slate-500 dark:text-slate-300">suggested: {rec.recommended_action_type}</span>
              )}
              {rec.status && rec.status !== "open" && (
                <span className="capitalize text-blue-600 dark:text-blue-400">{rec.status.replace(/_/g, " ")}</span>
              )}
            </div>
          </div>
        </div>
        <StatusBadge label={rec.severity || rec.priority} tone={priorityTone[rec.severity || rec.priority] || "info"} />
      </div>

      {(onStatusChange || onInspect || onProposeAction) && (
        <div className="flex flex-wrap gap-2 mt-3">
          {onInspect && (
            <button
              onClick={() => onInspect(rec.id)}
              className="flex items-center gap-1 text-xs font-medium px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
            >
              <Eye size={12} /> Details
            </button>
          )}
          {onProposeAction && (
            <button
              onClick={() => onProposeAction(rec)}
              className="flex items-center gap-1 text-xs font-medium px-3 py-1.5 rounded-lg text-white bg-gradient-to-r from-blue-600 to-purple-600 hover:opacity-95"
            >
              <PlayCircle size={12} /> Propose Action
            </button>
          )}
          {onStatusChange && rec.status !== "in_progress" && (
            <button
              onClick={() => onStatusChange(rec.id, "in_progress")}
              className="text-xs font-medium px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
            >
              Start
            </button>
          )}
          {onStatusChange && (
            <button
              onClick={() => onStatusChange(rec.id, "resolved")}
              className="text-xs font-medium px-3 py-1.5 rounded-lg border border-emerald-200 dark:border-emerald-500/30 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-50 dark:hover:bg-emerald-500/10"
            >
              Mark resolved
            </button>
          )}
          {onStatusChange && (
            <button
              onClick={() => onStatusChange(rec.id, "dismissed")}
              className="text-xs font-medium px-3 py-1.5 rounded-lg text-slate-500 hover:bg-slate-50 dark:hover:bg-slate-800"
            >
              Dismiss
            </button>
          )}
        </div>
      )}
    </div>
  );
}
