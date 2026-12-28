import api from "./api";

export const revenueIntelligenceService = {
  getMethodology: () => api.get("/revenue-intelligence/methodology").then((r) => r.data),
  getDataAvailability: () => api.get("/revenue-intelligence/data-availability").then((r) => r.data),
  getOverview: () => api.get("/revenue-intelligence/overview").then((r) => r.data),
  listRuns: (params = {}) => api.get("/revenue-intelligence/runs", { params }).then((r) => r.data),
  createRun: (payload) => api.post("/revenue-intelligence/runs", payload).then((r) => r.data),
  getRun: (runId) => api.get(`/revenue-intelligence/runs/${runId}`).then((r) => r.data),
  getOpportunities: (params = {}) => api.get("/revenue-intelligence/opportunities", { params }).then((r) => r.data),
  simulateScenario: (payload) => api.post("/revenue-intelligence/scenarios/simulate", payload).then((r) => r.data),
  listScenarios: (params = {}) => api.get("/revenue-intelligence/scenarios", { params }).then((r) => r.data),
  getStrategicIntegration: (runId) =>
    api.get(`/revenue-intelligence/runs/${runId}/strategic-integration`).then((r) => r.data),
};
