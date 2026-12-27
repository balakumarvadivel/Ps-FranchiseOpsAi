import api from "./api";

export const operationsService = {
  health: () => api.get("/operations/health").then((r) => r.data),
  overview: (windowHours = 24) =>
    api.get("/operations/overview", { params: { window_hours: windowHours } }).then((r) => r.data),
  agents: (params = {}) => api.get("/operations/agents", { params }).then((r) => r.data),
  executions: (params = {}) => api.get("/operations/executions", { params }).then((r) => r.data),
  incidents: (params = {}) => api.get("/operations/incidents", { params }).then((r) => r.data),
  evaluateIncidents: (windowHours = 24) =>
    api.post("/operations/incidents/evaluate", null, { params: { window_hours: windowHours } }).then((r) => r.data),
  acknowledgeIncident: (ref, notes) =>
    api.post(`/operations/incidents/${ref}/acknowledge`, { notes: notes || undefined }).then((r) => r.data),
  resolveIncident: (ref, notes) =>
    api.post(`/operations/incidents/${ref}/resolve`, { notes: notes || undefined }).then((r) => r.data),
  suppressIncident: (ref, notes) =>
    api.post(`/operations/incidents/${ref}/suppress`, { notes: notes || undefined }).then((r) => r.data),
  recovery: (limit = 50) => api.get("/operations/recovery", { params: { limit } }).then((r) => r.data),
  runSafeRecovery: () => api.post("/operations/recovery/run").then((r) => r.data),
  resetBreaker: (breakerKey) => api.post(`/operations/recovery/breakers/${breakerKey}/reset`).then((r) => r.data),
  events: (params = {}) => api.get("/operations/events", { params }).then((r) => r.data),
};
