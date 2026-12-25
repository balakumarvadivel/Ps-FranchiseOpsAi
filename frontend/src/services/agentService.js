import api from "./api";

export const agentService = {
  list: () => api.get("/agents").then((r) => r.data),
  run: (agentKey, outletId = null) =>
    api.post(`/agents/${agentKey}/run`, outletId ? { outlet_id: Number(outletId) } : {}).then((r) => r.data),
  retry: (agentKey, outletId = null) =>
    api.post(`/agents/${agentKey}/retry`, outletId ? { outlet_id: Number(outletId) } : {}).then((r) => r.data),
  toggle: (agentKey, isEnabled) =>
    api.put(`/agents/${agentKey}/toggle`, { is_enabled: isEnabled }).then((r) => r.data),
  updateConfig: (agentKey, payload) =>
    api.put(`/agents/${agentKey}/config`, payload).then((r) => r.data),
  events: (params = {}) => api.get("/agents/events", { params }).then((r) => r.data),
  runAll: (outletId = null) =>
    api.post("/agents/run-all", outletId ? { outlet_id: Number(outletId) } : {}).then((r) => r.data),
  dispatchEvent: (payload) => api.post("/agents/events/dispatch", payload).then((r) => r.data),
  executions: (params = {}) => api.get("/agents/executions", { params }).then((r) => r.data),
  messages: (params = {}) => api.get("/agents/messages", { params }).then((r) => r.data),
  correlations: (params = {}) => api.get("/agents/correlations", { params }).then((r) => r.data),
  updateCorrelationStatus: (id, status) =>
    api.put(`/agents/correlations/${id}/status`, { status }).then((r) => r.data),
  workflows: (params = {}) => api.get("/agents/workflows", { params }).then((r) => r.data),
  decideWorkflow: (id, decision, notes = "") =>
    api.put(`/agents/workflows/${id}/decision`, { decision, notes: notes || undefined }).then((r) => r.data),
  integrations: () => api.get("/agents/integrations").then((r) => r.data),
  realtimeStatus: () => api.get("/agents/realtime/status").then((r) => r.data),
};
