import api from "./api";

export const integrationService = {
  registry: () => api.get("/integrations/registry").then((r) => r.data),
  summary: () => api.get("/integrations/summary").then((r) => r.data),
  listConnectors: (params) => api.get("/integrations/connectors", { params }).then((r) => r.data),
  getConnector: (id) => api.get(`/integrations/connectors/${id}`).then((r) => r.data),
  createConnector: (payload) => api.post("/integrations/connectors", payload).then((r) => r.data),
  updateConfig: (id, payload) => api.put(`/integrations/connectors/${id}/config`, payload).then((r) => r.data),
  setStatus: (id, payload) => api.put(`/integrations/connectors/${id}/status`, payload).then((r) => r.data),
  configVersions: (id) => api.get(`/integrations/connectors/${id}/config-versions`).then((r) => r.data),
  attachCredential: (id, payload) => api.post(`/integrations/connectors/${id}/credentials`, payload).then((r) => r.data),
  testConnection: (id) => api.post(`/integrations/connectors/${id}/test`).then((r) => r.data),
  healthCheck: (id) => api.post(`/integrations/connectors/${id}/health-check`).then((r) => r.data),
  healthChecks: (id, params) => api.get(`/integrations/connectors/${id}/health-checks`, { params }).then((r) => r.data),
  triggerSync: (id, payload) => api.post(`/integrations/connectors/${id}/sync`, payload).then((r) => r.data),
  syncRuns: (id, params) => api.get(`/integrations/connectors/${id}/sync-runs`, { params }).then((r) => r.data),
  connectorEvents: (id, params) => api.get(`/integrations/connectors/${id}/events`, { params }).then((r) => r.data),
  connectorAudit: (id, params) => api.get(`/integrations/connectors/${id}/audit`, { params }).then((r) => r.data),
  listEvents: (params) => api.get("/integrations/events", { params }).then((r) => r.data),
  retryEvent: (eventId) => api.post(`/integrations/events/${eventId}/retry`).then((r) => r.data),
};
