import api from "./api";

export const enterpriseGovernanceService = {
  listPolicies: () => api.get("/enterprise-governance/policies").then((r) => r.data),
  updatePolicy: (id, payload) => api.put(`/enterprise-governance/policies/${id}`, payload).then((r) => r.data),
  listRuns: (params = {}) => api.get("/enterprise-governance/runs", { params }).then((r) => r.data),
  createRun: (payload) => api.post("/enterprise-governance/runs", payload).then((r) => r.data),
  getScorecard: () => api.get("/enterprise-governance/scorecard").then((r) => r.data),
  listIssues: (params = {}) => api.get("/enterprise-governance/issues", { params }).then((r) => r.data),
  acknowledgeIssue: (id, payload) => api.post(`/enterprise-governance/issues/${id}/acknowledge`, payload).then((r) => r.data),
  resolveIssue: (id, payload) => api.post(`/enterprise-governance/issues/${id}/resolve`, payload).then((r) => r.data),
  acceptRisk: (id, payload) => api.post(`/enterprise-governance/issues/${id}/accept-risk`, payload).then((r) => r.data),
};
