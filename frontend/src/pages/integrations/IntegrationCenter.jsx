import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Plug, RefreshCw, Activity, ShieldCheck, AlertTriangle, CheckCircle2,
  XCircle, KeyRound, Play, Webhook, Power, ScrollText, Plus, History, Layers,
} from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { KPICard } from "../../components/common/KPICard";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, ErrorState, EmptyState } from "../../components/common/States";
import { integrationService } from "../../services/integrationService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";

const STATUS_TONE = {
  connected: "success",
  configured: "info",
  draft: "info",
  degraded: "warning",
  disconnected: "danger",
  disabled: "warning",
  completed: "success",
  partially_completed: "warning",
  running: "info",
  failed: "danger",
  skipped_locked: "warning",
  processed: "success",
  duplicate: "info",
  rejected: "danger",
  received: "info",
};

const HEALTH_TONE = {
  healthy: "success",
  degraded: "warning",
  unhealthy: "danger",
  not_configured: "warning",
  unknown: "info",
};

function apiErrorMessage(err, fallback) {
  return err?.response?.data?.message || err?.response?.data?.detail || err?.message || fallback;
}

export default function IntegrationCenter() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const isAdminOrRM = ["admin", "regional_manager"].includes(user?.role);
  const queryClient = useQueryClient();
  const toast = useToast();

  const [tab, setTab] = useState("connectors"); // connectors | catalog | events
  const [selectedId, setSelectedId] = useState(null);
  const [showCreate, setShowCreate] = useState(false);
  const [confirmOp, setConfirmOp] = useState(null); // { id, op, entityType?, nextEnabled? }
  const [credSlot, setCredSlot] = useState("api_token");
  const [credRef, setCredRef] = useState("");
  const [createForm, setCreateForm] = useState({
    connector_key: "",
    name: "",
    provider_type: "generic_rest",
    auth_method: "bearer_env",
    description: "",
    base_url: "",
    allowed_hosts: "",
  });

  const summaryQ = useQuery({ queryKey: ["integrations", "summary"], queryFn: integrationService.summary });
  const registryQ = useQuery({ queryKey: ["integrations", "registry"], queryFn: integrationService.registry });
  const connectorsQ = useQuery({
    queryKey: ["integrations", "connectors"],
    queryFn: () => integrationService.listConnectors({ page_size: 100 }),
  });
  const detailQ = useQuery({
    queryKey: ["integrations", "detail", selectedId],
    queryFn: () => integrationService.getConnector(selectedId),
    enabled: Boolean(selectedId),
  });
  const versionsQ = useQuery({
    queryKey: ["integrations", "versions", selectedId],
    queryFn: () => integrationService.configVersions(selectedId),
    enabled: Boolean(selectedId),
  });
  const auditQ = useQuery({
    queryKey: ["integrations", "audit", selectedId],
    queryFn: () => integrationService.connectorAudit(selectedId, { limit: 25 }),
    enabled: Boolean(selectedId),
  });
  const eventsQ = useQuery({
    queryKey: ["integrations", "events"],
    queryFn: () => integrationService.listEvents({ page_size: 100 }),
  });

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ["integrations"] });
    queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
  };

  const createMut = useMutation({
    mutationFn: (payload) => integrationService.createConnector(payload),
    onSuccess: (created) => {
      toast.success(`Connector '${created.connector_key}' registered.`);
      setShowCreate(false);
      setSelectedId(created.id);
      setCreateForm({
        connector_key: "",
        name: "",
        provider_type: "generic_rest",
        auth_method: "bearer_env",
        description: "",
        base_url: "",
        allowed_hosts: "",
      });
      refreshAll();
    },
    onError: (err) => toast.error(apiErrorMessage(err, "Failed to register connector")),
  });

  const opMut = useMutation({
    mutationFn: ({ id, op, entityType, nextEnabled }) => {
      if (op === "test") return integrationService.testConnection(id);
      if (op === "health") return integrationService.healthCheck(id);
      if (op === "sync") return integrationService.triggerSync(id, { entity_type: entityType || "inventory", sync_mode: "incremental" });
      if (op === "toggle") return integrationService.setStatus(id, { is_enabled: nextEnabled });
      if (op === "retry_event") return integrationService.retryEvent(id);
      throw new Error("Unsupported operation");
    },
    onSuccess: (res, vars) => {
      if (vars.op === "test" || vars.op === "health") {
        if (res.success) toast.success(res.diagnostic_summary || "Connection check succeeded.");
        else toast.error(res.diagnostic_summary || "Connection check reported failure/not configured.");
      } else if (vars.op === "sync") {
        toast.info(`Sync run #${res.id} finished with status: ${res.status}.`);
      } else if (vars.op === "toggle") {
        toast.success(`Connector ${res.is_enabled ? "enabled" : "disabled"}.`);
      } else if (vars.op === "retry_event") {
        toast.info(`Event #${res.id} retry status: ${res.status}.`);
      }
      setConfirmOp(null);
      refreshAll();
    },
    onError: (err) => toast.error(apiErrorMessage(err, "Operation failed")),
  });

  const credMut = useMutation({
    mutationFn: ({ id, slot_name, reference_key }) => integrationService.attachCredential(id, { slot_name, reference_key, provider_kind: "env" }),
    onSuccess: (res) => {
      toast.success(`Credential reference '${res.reference_key}' attached to slot '${res.slot_name}'.`);
      setCredRef("");
      refreshAll();
    },
    onError: (err) => toast.error(apiErrorMessage(err, "Failed to attach credential reference")),
  });

  const submitCreate = (e) => {
    e.preventDefault();
    const cfg = {};
    if (createForm.base_url.trim()) cfg.base_url = createForm.base_url.trim();
    if (createForm.allowed_hosts.trim()) {
      cfg.allowed_hosts = createForm.allowed_hosts.split(",").map((s) => s.trim()).filter(Boolean);
    }
    createMut.mutate({
      connector_key: createForm.connector_key.trim(),
      name: createForm.name.trim(),
      provider_type: createForm.provider_type,
      auth_method: createForm.auth_method,
      description: createForm.description.trim() || null,
      config_json: cfg,
    });
  };

  const summary = summaryQ.data;
  const connectors = connectorsQ.data || [];
  const registry = registryQ.data || [];
  const events = eventsQ.data || [];
  const detail = detailQ.data;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Integration Center"
        subtitle="External connectors, indirect credential references, sync health, HMAC webhooks, and audit history. No vendor integration is marked connected unless verified."
        actions={
          <div className="flex items-center gap-2">
            <button
              onClick={refreshAll}
              className="px-3 py-2 rounded-xl text-sm border border-slate-200 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 flex items-center gap-1.5"
            >
              <RefreshCw size={14} /> Refresh
            </button>
            {isAdmin && (
              <button
                onClick={() => setShowCreate((v) => !v)}
                className="px-3 py-2 rounded-xl text-sm bg-blue-600 hover:bg-blue-700 text-white flex items-center gap-1.5"
              >
                <Plus size={14} /> Register Connector
              </button>
            )}
          </div>
        }
      />

      {/* KPI Row */}
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-4">
        <KPICard title="Total Connectors" value={summary?.total_connectors ?? "—"} icon={Plug} />
        <KPICard title="Connected" value={summary?.connected ?? "—"} icon={CheckCircle2} tone="success" />
        <KPICard title="Degraded / Off" value={(summary?.degraded ?? 0) + (summary?.disconnected ?? 0)} icon={AlertTriangle} tone="warning" />
        <KPICard title="Failed Syncs" value={summary?.failed_syncs ?? "—"} icon={XCircle} tone="danger" />
        <KPICard title="Webhook Events" value={summary?.events_total ?? "—"} icon={Webhook} />
      </div>

      {/* Honest external-integration status banner */}
      <div className="rounded-xl border border-amber-200 dark:border-amber-500/30 bg-amber-50/70 dark:bg-amber-500/10 px-4 py-3 text-xs text-amber-800 dark:text-amber-200 flex items-start gap-2.5">
        <ShieldCheck size={16} className="mt-0.5 shrink-0" />
        <div>
          <strong>Security &amp; Honesty Guarantee:</strong> Connectors store only environment variable reference names (never raw API keys or passwords). Outbound HTTP calls enforce SSRF blocking, HTTPS-only by default, and redirect revalidation. Vendor contracts (<code>pos_inventory_base</code>, <code>hr_workforce_base</code>) remain honestly reported as <code>not_configured</code> until real vendor endpoints and credentials are supplied.
        </div>
      </div>

      {/* Create Connector Form (Admin only) */}
      {showCreate && isAdmin && (
        <GlassCard className="p-5">
          <h3 className="text-sm font-semibold mb-3">Register External Connector</h3>
          <form onSubmit={submitCreate} className="grid grid-cols-1 md:grid-cols-3 gap-3 text-sm">
            <input
              required
              placeholder="connector_key (e.g. pos-north-api)"
              value={createForm.connector_key}
              onChange={(e) => setCreateForm((f) => ({ ...f, connector_key: e.target.value }))}
              className="px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900"
            />
            <input
              required
              placeholder="Display Name"
              value={createForm.name}
              onChange={(e) => setCreateForm((f) => ({ ...f, name: e.target.value }))}
              className="px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900"
            />
            <select
              value={createForm.provider_type}
              onChange={(e) => {
                const pt = e.target.value;
                const spec = registry.find((r) => r.provider_type === pt);
                setCreateForm((f) => ({
                  ...f,
                  provider_type: pt,
                  auth_method: spec?.auth_methods?.[0] || "none",
                }));
              }}
              className="px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900"
            >
              {registry.map((r) => (
                <option key={r.provider_type} value={r.provider_type}>
                  {r.display_name} ({r.provider_type})
                </option>
              ))}
            </select>
            <input
              placeholder="Auth Method (e.g. bearer_env)"
              value={createForm.auth_method}
              onChange={(e) => setCreateForm((f) => ({ ...f, auth_method: e.target.value }))}
              className="px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900"
            />
            <input
              placeholder="HTTPS Base URL (optional)"
              value={createForm.base_url}
              onChange={(e) => setCreateForm((f) => ({ ...f, base_url: e.target.value }))}
              className="px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900"
            />
            <input
              placeholder="Allowed Hosts (comma-separated)"
              value={createForm.allowed_hosts}
              onChange={(e) => setCreateForm((f) => ({ ...f, allowed_hosts: e.target.value }))}
              className="px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900"
            />
            <input
              placeholder="Description (optional)"
              value={createForm.description}
              onChange={(e) => setCreateForm((f) => ({ ...f, description: e.target.value }))}
              className="md:col-span-2 px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowCreate(false)}
                className="px-3 py-2 rounded-lg border border-slate-300 dark:border-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={createMut.isPending}
                className="px-4 py-2 rounded-lg bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50"
              >
                {createMut.isPending ? "Saving..." : "Register"}
              </button>
            </div>
          </form>
        </GlassCard>
      )}

      {/* Tabs */}
      <div className="flex gap-2 border-b border-slate-200 dark:border-slate-800 pb-2">
        {[
          { key: "connectors", label: "Registered Connectors", icon: Plug },
          { key: "catalog", label: "Provider Catalog", icon: Layers },
          { key: "events", label: "Webhook & Event Log", icon: Webhook },
        ].map((t) => (
          <button
            key={t.key}
            onClick={() => setTab(t.key)}
            className={`px-3.5 py-2 rounded-xl text-sm font-medium flex items-center gap-1.5 transition ${
              tab === t.key
                ? "bg-blue-600 text-white"
                : "text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
            }`}
          >
            <t.icon size={15} /> {t.label}
          </button>
        ))}
      </div>

      {/* Tab 1: Registered Connectors */}
      {tab === "connectors" && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-5 space-y-3">
            {connectorsQ.isLoading && <CardSkeleton />}
            {connectorsQ.isError && <ErrorState message="Failed to load connectors" onRetry={connectorsQ.refetch} />}
            {!connectorsQ.isLoading && connectors.length === 0 && (
              <EmptyState
                title="No connectors registered yet"
                description="Register a REST API, HMAC webhook, SMTP gateway, or vendor contract connector to monitor health and sync runs."
              />
            )}
            {connectors.map((c) => (
              <GlassCard
                key={c.id}
                onClick={() => setSelectedId(c.id)}
                className={`p-4 cursor-pointer transition border ${
                  selectedId === c.id ? "ring-2 ring-blue-500 border-blue-500/40" : "hover:border-blue-300 dark:hover:border-slate-700"
                }`}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="font-semibold text-sm text-slate-900 dark:text-white">{c.name}</div>
                    <div className="text-xs text-slate-500">{c.connector_key} · {c.provider_type}</div>
                  </div>
                  <StatusBadge label={c.status} tone={STATUS_TONE[c.status] || "info"} />
                </div>
                <div className="flex items-center gap-2 mt-3 text-xs flex-wrap">
                  <StatusBadge label={`health: ${c.health_status}`} tone={HEALTH_TONE[c.health_status] || "info"} />
                  <span className="text-slate-500">v{c.config_version}</span>
                  <span className="text-slate-500">auth: {c.auth_method}</span>
                  {c.failure_count > 0 && <span className="text-red-500">{c.failure_count} failure(s)</span>}
                </div>
              </GlassCard>
            ))}
          </div>

          <div className="lg:col-span-7">
            {!selectedId && (
              <GlassCard className="p-8 text-center text-sm text-slate-500">
                Select a connector to inspect capabilities, masked credential references, health history, sync runs, config versions, and audit logs.
              </GlassCard>
            )}
            {selectedId && detailQ.isLoading && <CardSkeleton />}
            {selectedId && detail && (
              <GlassCard className="p-5 space-y-5">
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 dark:border-slate-800 pb-4">
                  <div>
                    <h3 className="text-lg font-semibold text-slate-900 dark:text-white">{detail.name}</h3>
                    <p className="text-xs text-slate-500">
                      Key: <code>{detail.connector_key}</code> · Provider: <code>{detail.provider_type}</code> · Config v{detail.config_version}
                    </p>
                  </div>
                  <div className="flex gap-2 flex-wrap">
                    <StatusBadge label={detail.status} tone={STATUS_TONE[detail.status] || "info"} />
                    <StatusBadge label={`health: ${detail.health_status}`} tone={HEALTH_TONE[detail.health_status] || "info"} />
                  </div>
                </div>

                {/* Controls */}
                {isAdminOrRM && (
                  <div className="flex flex-wrap gap-2">
                    <button
                      onClick={() => opMut.mutate({ id: detail.id, op: "test" })}
                      disabled={opMut.isPending}
                      className="px-3 py-1.5 rounded-lg text-xs font-medium bg-blue-600 text-white hover:bg-blue-700 flex items-center gap-1.5"
                    >
                      <Activity size={13} /> Test Connection
                    </button>
                    <button
                      onClick={() => setConfirmOp({ id: detail.id, op: "sync", entityType: "inventory" })}
                      disabled={opMut.isPending || !detail.is_enabled}
                      className="px-3 py-1.5 rounded-lg text-xs font-medium bg-emerald-600 text-white hover:bg-emerald-700 disabled:opacity-50 flex items-center gap-1.5"
                    >
                      <Play size={13} /> Sync Inventory
                    </button>
                    {isAdmin && (
                      <button
                        onClick={() => setConfirmOp({ id: detail.id, op: "toggle", nextEnabled: !detail.is_enabled })}
                        disabled={opMut.isPending}
                        className="px-3 py-1.5 rounded-lg text-xs font-medium border border-slate-300 dark:border-slate-700 hover:bg-slate-100 dark:hover:bg-slate-800 flex items-center gap-1.5"
                      >
                        <Power size={13} /> {detail.is_enabled ? "Disable" : "Enable"}
                      </button>
                    )}
                  </div>
                )}

                {confirmOp && confirmOp.id === detail.id && (
                  <div className="rounded-xl border border-blue-200 dark:border-blue-500/30 bg-blue-50/70 dark:bg-blue-500/10 p-3 flex items-center justify-between gap-3 text-xs">
                    <span>
                      Confirm {confirmOp.op === "sync" ? `manual ${confirmOp.entityType} sync` : (confirmOp.nextEnabled ? "enabling" : "disabling")} this connector?
                    </span>
                    <div className="flex gap-2">
                      <button onClick={() => setConfirmOp(null)} className="px-2.5 py-1 rounded border border-slate-300 dark:border-slate-700">Cancel</button>
                      <button
                        onClick={() => opMut.mutate(confirmOp)}
                        disabled={opMut.isPending}
                        className="px-2.5 py-1 rounded bg-blue-600 text-white"
                      >
                        Confirm
                      </button>
                    </div>
                  </div>
                )}

                {/* Capabilities */}
                <div>
                  <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">Capabilities</h4>
                  <div className="flex flex-wrap gap-1.5">
                    {(detail.capabilities || []).map((cap) => (
                      <span key={cap} className="px-2 py-0.5 rounded-md text-[11px] bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
                        {cap}
                      </span>
                    ))}
                  </div>
                </div>

                {/* Masked Credential References */}
                <div>
                  <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2 flex items-center gap-1.5">
                    <KeyRound size={13} /> Credential References (Env Var Names Only)
                  </h4>
                  {(detail.credentials || []).length === 0 ? (
                    <p className="text-xs text-slate-500">No credential references attached.</p>
                  ) : (
                    <div className="space-y-1.5">
                      {detail.credentials.map((cr) => (
                        <div key={cr.id} className="text-xs flex items-center justify-between px-3 py-2 rounded-lg bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800">
                          <div>
                            <span className="font-medium">{cr.slot_name}</span> → <code>{cr.reference_key}</code> (rot v{cr.rotation_version})
                          </div>
                          <StatusBadge label={cr.present_in_env ? "env_set" : "env_missing"} tone={cr.present_in_env ? "success" : "warning"} />
                        </div>
                      ))}
                    </div>
                  )}
                  {isAdmin && (
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        credMut.mutate({ id: detail.id, slot_name: credSlot, reference_key: credRef.trim() });
                      }}
                      className="flex flex-wrap gap-2 mt-2"
                    >
                      <select
                        value={credSlot}
                        onChange={(e) => setCredSlot(e.target.value)}
                        className="text-xs px-2.5 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900"
                      >
                        <option value="api_token">api_token</option>
                        <option value="api_key">api_key</option>
                        <option value="webhook_secret">webhook_secret</option>
                        <option value="username">username</option>
                        <option value="password">password</option>
                      </select>
                      <input
                        required
                        placeholder="ENV_VAR_NAME"
                        value={credRef}
                        onChange={(e) => setCredRef(e.target.value.toUpperCase())}
                        className="text-xs px-2.5 py-1.5 rounded-lg border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 flex-1 min-w-[160px]"
                      />
                      <button
                        type="submit"
                        disabled={credMut.isPending}
                        className="text-xs px-3 py-1.5 rounded-lg bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 font-medium"
                      >
                        Attach / Rotate
                      </button>
                    </form>
                  )}
                </div>

                {/* Recent Health Checks */}
                <div>
                  <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2 flex items-center gap-1.5">
                    <Activity size={13} /> Recent Health Checks
                  </h4>
                  {(detail.recent_health_checks || []).length === 0 ? (
                    <p className="text-xs text-slate-500">No connection checks executed yet.</p>
                  ) : (
                    <div className="space-y-1.5 max-h-44 overflow-y-auto">
                      {detail.recent_health_checks.map((hc) => (
                        <div key={hc.id} className="text-xs px-3 py-2 rounded-lg bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800 flex items-start justify-between gap-2">
                          <div>
                            <div className="font-medium">{hc.diagnostic_summary}</div>
                            <div className="text-[11px] text-slate-500">{hc.check_type} · {hc.duration_ms} ms {hc.error_category ? `· ${hc.error_category}` : ""}</div>
                          </div>
                          <StatusBadge label={hc.success ? "pass" : "fail"} tone={hc.success ? "success" : "danger"} />
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* Recent Sync Runs */}
                <div>
                  <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2 flex items-center gap-1.5">
                    <History size={13} /> Recent Sync Runs
                  </h4>
                  {(detail.recent_sync_runs || []).length === 0 ? (
                    <p className="text-xs text-slate-500">No sync runs recorded yet.</p>
                  ) : (
                    <div className="space-y-1.5 max-h-44 overflow-y-auto">
                      {detail.recent_sync_runs.map((sr) => (
                        <div key={sr.id} className="text-xs px-3 py-2 rounded-lg bg-slate-50 dark:bg-slate-900 border border-slate-200 dark:border-slate-800 flex items-start justify-between gap-2">
                          <div>
                            <div className="font-medium">#{sr.id} · {sr.entity_type} ({sr.sync_mode})</div>
                            <div className="text-[11px] text-slate-500">
                              disc:{sr.records_discovered} · +{sr.records_created} · ~{sr.records_updated} · skip:{sr.records_skipped} · rej:{sr.records_rejected}
                            </div>
                            {sr.error_summary && <div className="text-[11px] text-red-500 mt-0.5">{sr.error_summary}</div>}
                          </div>
                          <StatusBadge label={sr.status} tone={STATUS_TONE[sr.status] || "info"} />
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* Config Versions & Audit */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-2 border-t border-slate-200 dark:border-slate-800">
                  <div>
                    <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">Config Versions</h4>
                    <div className="space-y-1 max-h-36 overflow-y-auto text-xs">
                      {(versionsQ.data || []).map((v) => (
                        <div key={v.id} className="px-2.5 py-1.5 rounded bg-slate-50 dark:bg-slate-900">
                          <strong>v{v.version}</strong> — {v.reason || "Update"}
                        </div>
                      ))}
                    </div>
                  </div>
                  <div>
                    <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2 flex items-center gap-1">
                      <ScrollText size={12} /> Audit Trail
                    </h4>
                    <div className="space-y-1 max-h-36 overflow-y-auto text-xs">
                      {(auditQ.data || []).map((a) => (
                        <div key={a.id} className="px-2.5 py-1.5 rounded bg-slate-50 dark:bg-slate-900">
                          <strong>{a.event_name}</strong> ({a.actor_label})
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              </GlassCard>
            )}
          </div>
        </div>
      )}

      {/* Tab 2: Provider Catalog */}
      {tab === "catalog" && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {registryQ.isLoading && <CardSkeleton />}
          {registry.map((p) => (
            <GlassCard key={p.provider_type} className="p-4 space-y-2.5">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-white">{p.display_name}</h3>
                  <code className="text-[11px] text-slate-500">{p.provider_type}</code>
                </div>
                <StatusBadge
                  label={p.external_vendor_status === "real_transport" ? "real transport" : "contract only"}
                  tone={p.external_vendor_status === "real_transport" ? "success" : "warning"}
                />
              </div>
              <p className="text-xs text-slate-600 dark:text-slate-400">{p.description}</p>
              <div className="text-[11px] text-slate-500">
                <div><strong>Auth:</strong> {p.auth_methods.join(", ")}</div>
                <div><strong>Entities:</strong> {p.supported_entities.join(", ")}</div>
              </div>
            </GlassCard>
          ))}
        </div>
      )}

      {/* Tab 3: Webhook & Event Log */}
      {tab === "events" && (
        <GlassCard className="p-4">
          {eventsQ.isLoading && <CardSkeleton />}
          {!eventsQ.isLoading && events.length === 0 && (
            <EmptyState
              title="No connector webhook events received"
              description="Signed HMAC-SHA256 inbound events will appear here with verification status, deduplication, and delivery attempts."
            />
          )}
          {events.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-left text-slate-500 border-b border-slate-200 dark:border-slate-800">
                    <th className="py-2 pr-3">ID</th>
                    <th className="py-2 pr-3">Event Type</th>
                    <th className="py-2 pr-3">Status</th>
                    <th className="py-2 pr-3">HMAC / TS</th>
                    <th className="py-2 pr-3">Attempts</th>
                    <th className="py-2 pr-3">Error / Dispatch</th>
                    <th className="py-2">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800/60">
                  {events.map((ev) => (
                    <tr key={ev.id}>
                      <td className="py-2 pr-3">#{ev.id}</td>
                      <td className="py-2 pr-3 font-mono">{ev.event_type}</td>
                      <td className="py-2 pr-3"><StatusBadge label={ev.status} tone={STATUS_TONE[ev.status] || "info"} /></td>
                      <td className="py-2 pr-3">{ev.signature_valid ? "sig:ok" : "sig:bad"} / {ev.timestamp_valid ? "ts:ok" : "ts:bad"}</td>
                      <td className="py-2 pr-3">{ev.attempt_count}</td>
                      <td className="py-2 pr-3 max-w-[260px] truncate">{ev.error_reason || ev.dispatched_event_id || "—"}</td>
                      <td className="py-2">
                        {isAdminOrRM && ev.status === "failed" && ev.signature_valid && ev.timestamp_valid && (
                          <button
                            onClick={() => opMut.mutate({ id: ev.id, op: "retry_event" })}
                            disabled={opMut.isPending}
                            className="px-2 py-1 rounded bg-blue-600 text-white hover:bg-blue-700"
                          >
                            Retry
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </GlassCard>
      )}
    </div>
  );
}
