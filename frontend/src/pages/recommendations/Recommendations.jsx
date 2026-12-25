import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Sparkles, Lightbulb, X, ExternalLink, ScrollText, PlayCircle } from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { AIRecommendationCard } from "../../components/ai/AIRecommendationCard";
import { CardSkeleton, ErrorState, EmptyState } from "../../components/common/States";

import { recommendationService } from "../../services/aiService";
import { actionService } from "../../services/actionService";
import { inventoryService } from "../../services/inventoryService";
import { staffService } from "../../services/staffMarketingAuditService";
import { useToast } from "../../context/ToastContext";
import { priorityTone } from "../../utils/formatters";

const PRIORITIES = ["all", "critical", "high", "medium", "low"];
const ALLOWLISTED_TYPES = new Set([
  "inventory_status_update",
  "staff_shift_assignment",
  "recommendation_status_update",
  "internal_notification",
  "purchase_order_draft",
]);

function apiErrorMessage(err, fallback) {
  return err?.response?.data?.message || err?.response?.data?.detail || err?.message || fallback;
}

export default function Recommendations() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [priority, setPriority] = useState("all");
  const [selectedId, setSelectedId] = useState(searchParams.get("id") ? Number(searchParams.get("id")) : null);
  const [proposalRec, setProposalRec] = useState(null);
  const [proposalType, setProposalType] = useState("recommendation_status_update");
  const [proposalTitle, setProposalTitle] = useState("");
  const [autoSubmit, setAutoSubmit] = useState(true);
  const [formState, setFormState] = useState({});

  const queryClient = useQueryClient();
  const toast = useToast();

  useEffect(() => {
    const idParam = searchParams.get("id");
    if (idParam && Number(idParam) !== selectedId) setSelectedId(Number(idParam));
  }, [searchParams, selectedId]);

  const recsQ = useQuery({
    queryKey: ["recommendations", priority],
    queryFn: () => recommendationService.list(priority === "all" ? {} : { priority }),
  });

  const detailQ = useQuery({
    queryKey: ["recommendations", "detail", selectedId],
    queryFn: () => recommendationService.detail(selectedId),
    enabled: Boolean(selectedId),
  });

  const registryQ = useQuery({
    queryKey: ["actions", "registry"],
    queryFn: actionService.registry,
    enabled: Boolean(proposalRec),
  });
  const invQ = useQuery({
    queryKey: ["inventory", "picker", proposalRec?.outlet_id],
    queryFn: () => inventoryService.list(proposalRec?.outlet_id ? { outlet_id: proposalRec.outlet_id } : {}),
    enabled: Boolean(proposalRec && proposalType === "inventory_status_update"),
  });
  const prodQ = useQuery({
    queryKey: ["inventory", "products"],
    queryFn: inventoryService.listProducts,
    enabled: Boolean(proposalRec && proposalType === "purchase_order_draft"),
  });
  const supQ = useQuery({
    queryKey: ["inventory", "suppliers"],
    queryFn: inventoryService.suppliers,
    enabled: Boolean(proposalRec && proposalType === "purchase_order_draft"),
  });
  const empQ = useQuery({
    queryKey: ["staff", "employees", proposalRec?.outlet_id],
    queryFn: () => staffService.listEmployees(proposalRec?.outlet_id ? { outlet_id: proposalRec.outlet_id } : {}),
    enabled: Boolean(proposalRec && proposalType === "staff_shift_assignment"),
  });

  const refreshMutation = useMutation({
    mutationFn: recommendationService.refresh,
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["recommendations"] });
      queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
      toast.success(data?.message || "Recommendations refreshed.");
    },
    onError: (err) => toast.error(apiErrorMessage(err, "Could not refresh recommendations.")),
  });

  const statusMutation = useMutation({
    mutationFn: ({ id, status }) => recommendationService.updateStatus(id, status),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["recommendations"] });
      queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
    },
    onError: (err) => toast.error(apiErrorMessage(err, "Could not update recommendation status.")),
  });

  const proposeMutation = useMutation({
    mutationFn: (payload) => actionService.create(payload),
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["actions"] });
      queryClient.invalidateQueries({ queryKey: ["approvals"] });
      queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
      setProposalRec(null);
      toast.success(
        data.deduplicated
          ? `Linked existing action #${data.id}.`
          : `Action #${data.id} created (${data.status.replace(/_/g, " ")}).`
      );
      navigate(`/app/actions?id=${data.id}`);
    },
    onError: (err) => toast.error(apiErrorMessage(err, "Failed to create action proposal.")),
  });

  const openProposalModal = (rec) => {
    const suggested = ALLOWLISTED_TYPES.has(rec.recommended_action_type)
      ? rec.recommended_action_type
      : "recommendation_status_update";
    setProposalRec(rec);
    setProposalType(suggested);
    setProposalTitle(`Action for: ${rec.title}`.slice(0, 200));
    setAutoSubmit(true);
    setFormState({
      recommendation_status: "in_progress",
      warehouse_status: "in_stock",
      inventory_id: "",
      product_id: "",
      supplier_id: "",
      quantity: "10",
      unit_cost: "100",
      employee_id: "",
      shift_date: new Date(Date.now() + 86400000).toISOString().slice(0, 10),
      start_time: "09:00",
      end_time: "17:00",
      notif_title: rec.title,
      notif_message: rec.description || rec.title,
      notif_severity: rec.severity || rec.priority || "medium",
    });
  };

  const handleSubmitProposal = (e) => {
    e.preventDefault();
    if (!proposalRec) return;

    let actionPayload = {};
    if (proposalType === "recommendation_status_update") {
      actionPayload = {
        recommendation_id: proposalRec.id,
        status: formState.recommendation_status || "in_progress",
        reason: `Proposed from recommendation #${proposalRec.id}`,
      };
    } else if (proposalType === "inventory_status_update") {
      if (!formState.inventory_id) {
        toast.error("Select an inventory item.");
        return;
      }
      actionPayload = {
        inventory_id: Number(formState.inventory_id),
        warehouse_status: formState.warehouse_status || "in_stock",
        reason: `Proposed from recommendation #${proposalRec.id}`,
      };
    } else if (proposalType === "staff_shift_assignment") {
      if (!formState.employee_id) {
        toast.error("Select an employee.");
        return;
      }
      actionPayload = {
        employee_id: Number(formState.employee_id),
        shift_date: formState.shift_date,
        start_time: formState.start_time,
        end_time: formState.end_time,
        reason: `Proposed from recommendation #${proposalRec.id}`,
      };
    } else if (proposalType === "internal_notification") {
      actionPayload = {
        title: (formState.notif_title || proposalRec.title).slice(0, 250),
        message: formState.notif_message || proposalRec.description || proposalRec.title,
        severity: formState.notif_severity || "medium",
      };
    } else if (proposalType === "purchase_order_draft") {
      if (!formState.product_id) {
        toast.error("Select a product.");
        return;
      }
      actionPayload = {
        ...(formState.supplier_id ? { supplier_id: Number(formState.supplier_id) } : {}),
        items: [{
          product_id: Number(formState.product_id),
          quantity: Number(formState.quantity || 1),
          unit_cost: String(formState.unit_cost || "1"),
        }],
        notes: `Internal PO draft from recommendation #${proposalRec.id}`,
        currency: "INR",
      };
    }

    // Never sends client-side risk_class or approved flag — backend enforces policy.
    proposeMutation.mutate({
      action_type: proposalType,
      title: proposalTitle.trim() || `Action for #${proposalRec.id}`,
      description: proposalRec.description || undefined,
      outlet_id: proposalRec.outlet_id ?? undefined,
      source_recommendation_id: proposalRec.id,
      payload: actionPayload,
      idempotency_key: `rec:${proposalRec.id}:${proposalType}`,
      auto_submit: autoSubmit,
    });
  };

  const selectRec = (id) => {
    setSelectedId(id);
    const sp = new URLSearchParams(searchParams);
    sp.set("id", String(id));
    setSearchParams(sp, { replace: true });
  };

  const rows = (recsQ.data || []).filter((r) => r.status === "open" || r.status === "in_progress");
  const selectedSpec = (registryQ.data || []).find((s) => s.action_type === proposalType);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="AI ENGINE · RECOMMENDATIONS"
        title="Business Recommendation Engine"
        subtitle="Inspect evidence, source agents, and analysis methods, then create policy-governed action proposals directly into the Action Center."
        actions={
          <button
            onClick={() => refreshMutation.mutate()}
            disabled={refreshMutation.isPending}
            className="flex items-center gap-1.5 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-blue-600 to-purple-600 shadow-md shadow-blue-500/25 disabled:opacity-60"
          >
            <Sparkles size={15} /> {refreshMutation.isPending ? "Refreshing..." : "Refresh Recommendations"}
          </button>
        }
      />

      <div className="flex flex-wrap gap-2">
        {PRIORITIES.map((p) => (
          <button
            key={p}
            onClick={() => setPriority(p)}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium capitalize border transition-all ${
              priority === p
                ? "border-blue-300 bg-blue-50 text-blue-600 dark:bg-blue-500/10 dark:border-blue-500/30 dark:text-blue-400"
                : "border-slate-200 dark:border-slate-700 text-slate-500 dark:text-slate-400"
            }`}
          >
            {p}
          </button>
        ))}
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        <GlassCard className="p-5 lg:col-span-2">
          <div className="flex items-center gap-2 mb-1">
            <Lightbulb size={16} className="text-blue-500" />
            <h2 className="font-semibold text-slate-900 dark:text-white">Open Recommendations</h2>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">
            Generated from persisted outlet, inventory, and audit signals (confidence shown only when statistically derived).
          </p>

          {recsQ.isLoading ? (
            <CardSkeleton />
          ) : recsQ.isError ? (
            <ErrorState message="Couldn't load recommendations." onRetry={recsQ.refetch} />
          ) : rows.length === 0 ? (
            <EmptyState title="No recommendations yet" subtitle="Click 'Refresh Recommendations' to run the engine against live data." />
          ) : (
            <div className="space-y-2.5">
              {rows.map((rec) => (
                <AIRecommendationCard
                  key={rec.id}
                  rec={rec}
                  selected={selectedId === rec.id}
                  onInspect={selectRec}
                  onProposeAction={openProposalModal}
                  onStatusChange={(id, status) => statusMutation.mutate({ id, status })}
                />
              ))}
            </div>
          )}
        </GlassCard>

        <GlassCard className="p-4 space-y-4">
          {!selectedId ? (
            <EmptyState title="Select a recommendation" subtitle="Click Details to inspect evidence, source agent attribution, and audit history." />
          ) : detailQ.isLoading ? <CardSkeleton /> : detailQ.isError ? (
            <ErrorState message="Couldn't load recommendation details." onRetry={detailQ.refetch} />
          ) : (() => {
            const d = detailQ.data;
            return (
              <>
                <div>
                  <div className="flex flex-wrap items-center gap-2 mb-1">
                    <span className="font-mono text-[11px] text-slate-400">Rec #{d.id}</span>
                    <StatusBadge label={d.severity || d.priority} tone={priorityTone[d.severity || d.priority] || "info"} />
                    <StatusBadge label={d.status.replace(/_/g, " ")} tone="info" />
                  </div>
                  <h3 className="font-semibold text-slate-900 dark:text-white text-sm">{d.title}</h3>
                  {d.description && <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{d.description}</p>}
                </div>

                <div className="rounded-xl bg-slate-50 dark:bg-slate-900/60 p-3 text-xs space-y-1">
                  <p><span className="text-slate-400">Source agent:</span> <span className="font-mono">{d.source_agent || "unknown"}</span></p>
                  {d.source_execution_id != null && <p><span className="text-slate-400">Execution ID:</span> #{d.source_execution_id}</p>}
                  {d.analysis_method && <p><span className="text-slate-400">Method:</span> {d.analysis_method}</p>}
                  <p><span className="text-slate-400">Risk class:</span> {d.risk_class?.replace(/_/g, " ")}</p>
                  <p><span className="text-slate-400">Confidence:</span> {d.confidence != null ? `${Math.round(Number(d.confidence))}%` : "Not statistically derived"}</p>
                  {d.estimated_cost != null && <p><span className="text-slate-400">Estimated cost:</span> INR {Number(d.estimated_cost).toLocaleString("en-IN")}</p>}
                  {d.expected_impact && <p><span className="text-slate-400">Expected impact:</span> {d.expected_impact}</p>}
                  {d.review_at && <p><span className="text-slate-400">Review by:</span> {new Date(d.review_at).toLocaleDateString("en-IN")}</p>}
                  {d.expires_at && <p><span className="text-slate-400">Expires:</span> {new Date(d.expires_at).toLocaleDateString("en-IN")}</p>}
                </div>

                <div className="flex flex-wrap gap-1.5 text-[11px]">
                  <button
                    onClick={() => openProposalModal(d)}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-gradient-to-r from-blue-600 to-purple-600 text-white font-medium"
                  >
                    <PlayCircle size={12} /> Propose Action
                  </button>
                  {d.correlation_id && (
                    <Link
                      to={`/app/audit-trail?correlation_id=${encodeURIComponent(d.correlation_id)}`}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
                    >
                      <ScrollText size={11} /> Audit Trail
                    </Link>
                  )}
                  <Link
                    to="/app/actions"
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
                  >
                    <ExternalLink size={11} /> Action Center
                  </Link>
                </div>

                {d.evidence_json && Object.keys(d.evidence_json).length > 0 && (
                  <div className="border-t border-slate-100 dark:border-slate-800 pt-3">
                    <h4 className="text-xs font-semibold text-slate-700 dark:text-slate-200 mb-1.5">Supporting Evidence</h4>
                    <pre className="text-[10px] font-mono bg-slate-50 dark:bg-slate-900/60 p-2.5 rounded-lg overflow-x-auto max-h-40">
                      {JSON.stringify(d.evidence_json, null, 2)}
                    </pre>
                  </div>
                )}

                {(d.sources || []).length > 0 && (
                  <div className="border-t border-slate-100 dark:border-slate-800 pt-3 space-y-1">
                    <h4 className="text-xs font-semibold text-slate-700 dark:text-slate-200">Agent Attribution</h4>
                    {d.sources.map((src) => (
                      <p key={src.id} className="text-[11px] text-slate-500 dark:text-slate-400 font-mono">
                        {src.agent_key}{src.execution_id != null ? ` (exec #${src.execution_id})` : ""}
                      </p>
                    ))}
                  </div>
                )}

                {(d.audit_history || []).length > 0 && (
                  <div className="border-t border-slate-100 dark:border-slate-800 pt-3 space-y-1 max-h-36 overflow-y-auto">
                    <h4 className="text-xs font-semibold text-slate-700 dark:text-slate-200">History</h4>
                    {d.audit_history.map((h) => (
                      <p key={h.id} className="text-[11px] text-slate-500 dark:text-slate-400">
                        <span className="font-mono text-blue-600 dark:text-blue-400">{h.event_name}</span> · {h.actor_label}
                      </p>
                    ))}
                  </div>
                )}
              </>
            );
          })()}
        </GlassCard>
      </div>

      {/* Propose Action Modal */}
      {proposalRec && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl w-full max-w-lg p-5 shadow-2xl space-y-4">
            <div className="flex items-start justify-between gap-2">
              <div>
                <p className="text-[10px] font-mono uppercase tracking-wider text-blue-600 dark:text-blue-400">Recommendation #{proposalRec.id}</p>
                <h3 className="text-base font-semibold text-slate-900 dark:text-white">Propose Safe Action</h3>
              </div>
              <button onClick={() => setProposalRec(null)} aria-label="Close proposal dialog" className="p-1 rounded-lg hover:bg-slate-100 dark:hover:bg-slate-800">
                <X size={16} />
              </button>
            </div>

            <form onSubmit={handleSubmitProposal} className="space-y-3 text-xs">
              <div>
                <label className="block text-slate-500 mb-1">Action Type (server-allowlisted)</label>
                <select
                  value={proposalType}
                  onChange={(e) => setProposalType(e.target.value)}
                  className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-3 py-2"
                >
                  {(registryQ.data || Array.from(ALLOWLISTED_TYPES).map((t) => ({ action_type: t }))).map((s) => (
                    <option key={s.action_type} value={s.action_type}>{s.action_type}</option>
                  ))}
                </select>
                {selectedSpec && (
                  <p className="text-[11px] text-slate-400 mt-1">
                    Server policy: risk <strong>{selectedSpec.risk_class}</strong> · approval {selectedSpec.requires_approval ? "required" : "not required (low risk)"} · {selectedSpec.reversible ? "reversible" : "non-reversible"}
                  </p>
                )}
              </div>

              <div>
                <label className="block text-slate-500 mb-1">Proposal Title</label>
                <input
                  required
                  value={proposalTitle}
                  onChange={(e) => setProposalTitle(e.target.value)}
                  className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-3 py-2"
                />
              </div>

              {proposalType === "recommendation_status_update" && (
                <div>
                  <label className="block text-slate-500 mb-1">Target Status</label>
                  <select
                    value={formState.recommendation_status || "in_progress"}
                    onChange={(e) => setFormState((f) => ({ ...f, recommendation_status: e.target.value }))}
                    className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-3 py-2"
                  >
                    <option value="in_progress">in_progress</option>
                    <option value="resolved">resolved</option>
                    <option value="dismissed">dismissed</option>
                    <option value="open">open</option>
                  </select>
                </div>
              )}

              {proposalType === "inventory_status_update" && (
                <div className="grid grid-cols-2 gap-2">
                  <div>
                    <label className="block text-slate-500 mb-1">Inventory Item</label>
                    <select
                      required
                      value={formState.inventory_id || ""}
                      onChange={(e) => setFormState((f) => ({ ...f, inventory_id: e.target.value }))}
                      className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-2"
                    >
                      <option value="">Select item...</option>
                      {(invQ.data || []).map((it) => (
                        <option key={it.id} value={it.id}>#{it.id} {it.product_name || `Product ${it.product_id}`} ({it.quantity})</option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-slate-500 mb-1">New Warehouse Status</label>
                    <select
                      value={formState.warehouse_status || "in_stock"}
                      onChange={(e) => setFormState((f) => ({ ...f, warehouse_status: e.target.value }))}
                      className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-2"
                    >
                      {["in_stock", "low_stock", "out_of_stock", "overstock"].map((st) => (
                        <option key={st} value={st}>{st}</option>
                      ))}
                    </select>
                  </div>
                </div>
              )}

              {proposalType === "staff_shift_assignment" && (
                <div className="space-y-2">
                  <div>
                    <label className="block text-slate-500 mb-1">Employee</label>
                    <select
                      required
                      value={formState.employee_id || ""}
                      onChange={(e) => setFormState((f) => ({ ...f, employee_id: e.target.value }))}
                      className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-2"
                    >
                      <option value="">Select employee...</option>
                      {(empQ.data || []).map((emp) => (
                        <option key={emp.id} value={emp.id}>{emp.full_name} ({emp.designation || "staff"})</option>
                      ))}
                    </select>
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    <input type="date" value={formState.shift_date || ""} onChange={(e) => setFormState((f) => ({ ...f, shift_date: e.target.value }))} className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1.5" />
                    <input type="time" value={formState.start_time || "09:00"} onChange={(e) => setFormState((f) => ({ ...f, start_time: e.target.value }))} className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1.5" />
                    <input type="time" value={formState.end_time || "17:00"} onChange={(e) => setFormState((f) => ({ ...f, end_time: e.target.value }))} className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2 py-1.5" />
                  </div>
                </div>
              )}

              {proposalType === "internal_notification" && (
                <div className="space-y-2">
                  <input value={formState.notif_title || ""} onChange={(e) => setFormState((f) => ({ ...f, notif_title: e.target.value }))} placeholder="Notification title" className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-3 py-2" />
                  <textarea rows={2} value={formState.notif_message || ""} onChange={(e) => setFormState((f) => ({ ...f, notif_message: e.target.value }))} placeholder="Message (in-app only)" className="w-full rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-3 py-2" />
                </div>
              )}

              {proposalType === "purchase_order_draft" && (
                <div className="space-y-2">
                  <p className="text-[11px] text-amber-600 dark:text-amber-400">
                    Internal PO draft only — external supplier dispatch is not connected and no money moves.
                  </p>
                  <div className="grid grid-cols-2 gap-2">
                    <select required value={formState.product_id || ""} onChange={(e) => setFormState((f) => ({ ...f, product_id: e.target.value }))} className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-2">
                      <option value="">Select product...</option>
                      {(prodQ.data || []).map((p) => (
                        <option key={p.id} value={p.id}>{p.name} ({p.sku})</option>
                      ))}
                    </select>
                    <select value={formState.supplier_id || ""} onChange={(e) => setFormState((f) => ({ ...f, supplier_id: e.target.value }))} className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-2">
                      <option value="">Supplier (optional)</option>
                      {(supQ.data || []).map((sup) => (
                        <option key={sup.id} value={sup.id}>{sup.name}</option>
                      ))}
                    </select>
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <input type="number" min="1" value={formState.quantity || "10"} onChange={(e) => setFormState((f) => ({ ...f, quantity: e.target.value }))} placeholder="Quantity" className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-2" />
                    <input type="number" min="1" step="0.01" value={formState.unit_cost || "100"} onChange={(e) => setFormState((f) => ({ ...f, unit_cost: e.target.value }))} placeholder="Unit cost (INR)" className="rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 px-2.5 py-2" />
                  </div>
                </div>
              )}

              <label className="flex items-center gap-2 text-slate-600 dark:text-slate-300 pt-1">
                <input type="checkbox" checked={autoSubmit} onChange={(e) => setAutoSubmit(e.target.checked)} />
                Submit immediately (routes to Approval Inbox if required by policy)
              </label>

              <div className="flex justify-end gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
                <button type="button" onClick={() => setProposalRec(null)} className="px-3.5 py-2 rounded-lg border border-slate-200 dark:border-slate-700">
                  Cancel
                </button>
                <button type="submit" disabled={proposeMutation.isPending} className="px-4 py-2 rounded-lg bg-gradient-to-r from-blue-600 to-purple-600 text-white font-medium disabled:opacity-60">
                  {proposeMutation.isPending ? "Creating..." : "Create Proposal"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
