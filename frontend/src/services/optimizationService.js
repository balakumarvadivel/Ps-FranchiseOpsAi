import api from "./api";

export const optimizationService = {
  getOverview: () => api.get("/optimization/overview").then((r) => r.data),
  listRuns: (params = {}) => api.get("/optimization/runs", { params }).then((r) => r.data),
  createRun: (payload) => api.post("/optimization/runs", payload).then((r) => r.data),
  getRun: (runId) => api.get(`/optimization/runs/${runId}`).then((r) => r.data),
  getWorkforceForecast: (outletId, params = {}) =>
    api.get(`/optimization/outlets/${outletId}/workforce-forecast`, { params }).then((r) => r.data),
  getOutletRisk: (outletId, params = {}) =>
    api.get(`/optimization/outlets/${outletId}/risk`, { params }).then((r) => r.data),
  materializeRecommendations: (runId) =>
    api.post(`/optimization/runs/${runId}/materialize-recommendations`).then((r) => r.data),
  triggerOrchestration: (runId) =>
    api.post(`/optimization/runs/${runId}/orchestrate`).then((r) => r.data),
  simulateScenario: (payload) =>
    api.post("/optimization/scenarios/simulate", payload).then((r) => r.data),
  listScenarios: (params = {}) =>
    api.get("/optimization/scenarios", { params }).then((r) => r.data),
  getGovernance: () => api.get("/optimization/governance").then((r) => r.data),
};
