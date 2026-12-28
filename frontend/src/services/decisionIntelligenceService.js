import api from "./api";

export const decisionIntelligenceService = {
  getMethodology: () => api.get("/decision-intelligence/methodology").then((r) => r.data),
  getCoverage: () => api.get("/decision-intelligence/coverage").then((r) => r.data),
  getOverview: () => api.get("/decision-intelligence/overview").then((r) => r.data),
  generateExplanation: (payload) => api.post("/decision-intelligence/explanations/generate", payload).then((r) => r.data),
  listExplanations: (params = {}) => api.get("/decision-intelligence/explanations", { params }).then((r) => r.data),
  getExplanation: (id) => api.get(`/decision-intelligence/explanations/${id}`).then((r) => r.data),
  getVersions: (id) => api.get(`/decision-intelligence/explanations/${id}/versions`).then((r) => r.data),
  getOutcomes: (id) => api.get(`/decision-intelligence/explanations/${id}/outcomes`).then((r) => r.data),
  recordOutcome: (id, payload) => api.post(`/decision-intelligence/explanations/${id}/outcomes`, payload).then((r) => r.data),
};
