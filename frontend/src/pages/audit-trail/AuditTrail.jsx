import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ScrollText, RefreshCw, ExternalLink, Search, ShieldCheck, ChevronLeft, ChevronRight } from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, ErrorState, EmptyState } from "../../components/common/States";
import { auditTrailService } from "../../services/auditTrailService";

const ENTITY_TYPES = ["", "recommendation", "workflow", "workflow_definition", "approval", "action"];

function entityLink(entityType, entityId) {
  if (!entityId) return null;
  if (entityType === "recommendation") return `/app/recommendations?id=${entityId}`;
  if (entityType === "workflow") return `/app/workflows?id=${entityId}`;
  if (entityType === "approval") return `/app/approvals?id=${entityId}`;
  if (entityType === "action") return `/app/actions?id=${entityId}`;
  return null;
}

function eventTone(eventName = "") {
  if (eventName.includes("failed") || eventName.includes("rejected") || eventName.includes("intervention")) return "danger";
  if (eventName.includes("completed") || eventName.includes("approved") || eventName.includes("compensated")) return "success";
  if (eventName.includes("paused") || eventName.includes("pending") || eventName.includes("expired") || eventName.includes("cancelled")) return "warning";
  return "info";
}

export default function AuditTrail() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [entityType, setEntityType] = useState(searchParams.get("entity_type") || "");
  const [correlationId, setCorrelationId] = useState(searchParams.get("correlation_id") || "");
  const [eventName, setEventName] = useState(searchParams.get("event_name") || "");
  const [page, setPage] = useState(1);
  const pageSize = 25;

  useEffect(() => {
    const corr = searchParams.get("correlation_id");
    if (corr !== null && corr !== correlationId) {
      setCorrelationId(corr);
      setPage(1);
    }
    const et = searchParams.get("entity_type");
    if (et !== null && et !== entityType) {
      setEntityType(et);
      setPage(1);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams]);

  const params = {
    page,
    page_size: pageSize,
    ...(entityType ? { entity_type: entityType } : {}),
    ...(correlationId.trim() ? { correlation_id: correlationId.trim() } : {}),
    ...(eventName.trim() ? { event_name: eventName.trim() } : {}),
  };

  const q = useQuery({
    queryKey: ["audit-trail", params],
    queryFn: () => auditTrailService.list(params),
  });

  const applyFilter = (nextCorr, nextEntity, nextEvent) => {
    setPage(1);
    const sp = new URLSearchParams();
    if (nextCorr.trim()) sp.set("correlation_id", nextCorr.trim());
    if (nextEntity) sp.set("entity_type", nextEntity);
    if (nextEvent.trim()) sp.set("event_name", nextEvent.trim());
    setSearchParams(sp, { replace: true });
  };

  const items = q.data?.items || [];
  const total = q.data?.total || 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="GOVERNANCE · APPEND-ONLY DECISION LOG"
        title="Audit Trail"
        subtitle="Chronological, immutable record of recommendations, workflows, approvals, safe action executions, verifications, and compensations."
        actions={
          <button
            onClick={() => q.refetch()}
            className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-medium border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
          >
            <RefreshCw size={14} /> Refresh
          </button>
        }
      />

      <GlassCard className="p-4 flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[200px]">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
          <input
            value={correlationId}
            onChange={(e) => { setCorrelationId(e.target.value); applyFilter(e.target.value, entityType, eventName); }}
            placeholder="Filter by correlation ID..."
            aria-label="Filter by correlation ID"
            className="w-full pl-8 pr-3 py-2 text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900"
          />
        </div>
        <select
          value={entityType}
          onChange={(e) => { setEntityType(e.target.value); applyFilter(correlationId, e.target.value, eventName); }}
          aria-label="Filter by entity type"
          className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2"
        >
          {ENTITY_TYPES.map((t) => (
            <option key={t || "all"} value={t}>{t ? t.replace(/_/g, " ") : "All entity types"}</option>
          ))}
        </select>
        <input
          value={eventName}
          onChange={(e) => { setEventName(e.target.value); applyFilter(correlationId, entityType, e.target.value); }}
          placeholder="Exact event name (optional)"
          aria-label="Filter by event name"
          className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2 min-w-[180px]"
        />
        {(correlationId || entityType || eventName) && (
          <button
            onClick={() => { setCorrelationId(""); setEntityType(""); setEventName(""); applyFilter("", "", ""); }}
            className="text-xs px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 text-slate-500 hover:bg-slate-50 dark:hover:bg-slate-800"
          >
            Clear
          </button>
        )}
      </GlassCard>

      <GlassCard className="p-5 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ScrollText size={16} className="text-blue-500" />
            <h2 className="font-semibold text-slate-900 dark:text-white text-sm">Recorded Events</h2>
            <span className="text-[11px] text-slate-400">({total} total)</span>
          </div>
          <span className="inline-flex items-center gap-1 text-[11px] text-emerald-600 dark:text-emerald-400">
            <ShieldCheck size={13} /> Read-only · Append-only
          </span>
        </div>

        {q.isLoading ? <CardSkeleton /> : q.isError ? (
          <ErrorState message="Couldn't load audit trail." onRetry={q.refetch} />
        ) : items.length === 0 ? (
          <EmptyState title="No audit entries match filters" subtitle="Actions across recommendations, workflows, approvals, and executions are logged here automatically." />
        ) : (
          <div className="space-y-2">
            {items.map((e) => {
              const link = entityLink(e.entity_type, e.entity_id);
              return (
                <div key={e.id} className="rounded-xl border border-slate-200 dark:border-slate-800 p-3.5 text-xs space-y-1.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <StatusBadge label={e.event_name} tone={eventTone(e.event_name)} />
                      <span className="font-mono text-[11px] text-slate-500 dark:text-slate-400">
                        {e.entity_type} #{e.entity_id}
                      </span>
                      {e.outlet_id != null && <span className="text-[11px] text-slate-400">outlet #{e.outlet_id}</span>}
                    </div>
                    <span className="text-[11px] text-slate-400">
                      {e.created_at ? new Date(e.created_at).toLocaleString("en-IN") : "—"}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-slate-500 dark:text-slate-400">
                    <span>Actor: <strong className="text-slate-700 dark:text-slate-200">{e.actor_label}</strong> ({e.actor_type})</span>
                    {(e.from_state || e.to_state) && (
                      <span>Transition: {e.from_state || "—"} → <strong>{e.to_state || "—"}</strong></span>
                    )}
                    {e.correlation_id && (
                      <button
                        onClick={() => { setCorrelationId(e.correlation_id); applyFilter(e.correlation_id, "", ""); }}
                        className="font-mono text-[10px] text-blue-600 dark:text-blue-400 hover:underline"
                        title="Filter trace by correlation ID"
                      >
                        corr: {e.correlation_id.slice(0, 12)}…
                      </button>
                    )}
                    {link && (
                      <Link to={link} className="inline-flex items-center gap-1 text-blue-600 dark:text-blue-400 hover:underline">
                        <ExternalLink size={10} /> Open record
                      </Link>
                    )}
                  </div>
                  {e.reason && <p className="text-slate-600 dark:text-slate-300">{e.reason}</p>}
                </div>
              );
            })}
          </div>
        )}

        {totalPages > 1 && (
          <div className="flex items-center justify-between pt-2 border-t border-slate-100 dark:border-slate-800 text-xs">
            <span className="text-slate-400">Page {page} of {totalPages}</span>
            <div className="flex items-center gap-1.5">
              <button
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 disabled:opacity-40"
              >
                <ChevronLeft size={13} /> Prev
              </button>
              <button
                disabled={page >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                className="flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 disabled:opacity-40"
              >
                Next <ChevronRight size={13} />
              </button>
            </div>
          </div>
        )}
      </GlassCard>
    </div>
  );
}
