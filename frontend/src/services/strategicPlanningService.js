import api from "./api";

export const strategicPlanningService = {
  getMethodology: () => api.get("/strategic-planning/methodology").then((r) => r.data),
  getCapabilities: () => api.get("/strategic-planning/capabilities").then((r) => r.data),
  listRuns: (params = {}) => api.get("/strategic-planning/runs", { params }).then((r) => r.data),
  createRun: (payload) => api.post("/strategic-planning/runs", payload).then((r) => r.data),
  getRun: (runId) => api.get(`/strategic-planning/runs/${runId}`).then((r) => r.data),
  getContributions: (runId) => api.get(`/strategic-planning/runs/${runId}/contributions`).then((r) => r.data),
  getConflicts: (runId) => api.get(`/strategic-planning/runs/${runId}/conflicts`).then((r) => r.data),
  resolveConflict: (conflictId, payload) =>
    api.post(`/strategic-planning/conflicts/${conflictId}/resolve`, payload).then((r) => r.data),
  getStrategies: (runId) => api.get(`/strategic-planning/runs/${runId}/strategies`).then((r) => r.data),
  getConstraints: (runId) => api.get(`/strategic-planning/runs/${runId}/constraints`).then((r) => r.data),
  listPlans: (params = {}) => api.get("/strategic-planning/plans", { params }).then((r) => r.data),
  getPlan: (planId) => api.get(`/strategic-planning/plans/${planId}`).then((r) => r.data),
  submitPlan: (planId) => api.post(`/strategic-planning/plans/${planId}/submit`).then((r) => r.data),
  decidePlan: (planId, payload) => api.post(`/strategic-planning/plans/${planId}/decision`, payload).then((r) => r.data),
  recordOutcome: (planId, payload) => api.post(`/strategic-planning/plans/${planId}/outcomes`, payload).then((r) => r.data),
  compareScenarios: (payload) => api.post("/strategic-planning/scenarios/compare", payload).then((r) => r.data),
  listOutcomes: () => api.get("/strategic-planning/outcomes").then((r) => r.data),
};
