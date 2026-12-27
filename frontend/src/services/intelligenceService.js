import api from "./api";

export const intelligenceService = {
  providerStatus: () => api.get("/intelligence/providers/status").then((r) => r.data),
  dashboard: () => api.get("/intelligence/dashboard").then((r) => r.data),

  listInvestigations: (params = {}) => api.get("/intelligence/investigations", { params }).then((r) => r.data),
  createInvestigation: (payload) => api.post("/intelligence/investigations", payload).then((r) => r.data),
  getInvestigation: (ref) => api.get(`/intelligence/investigations/${ref}`).then((r) => r.data),
  getFindings: (ref) => api.get(`/intelligence/investigations/${ref}/findings`).then((r) => r.data),
  getEvidence: (ref) => api.get(`/intelligence/investigations/${ref}/evidence`).then((r) => r.data),
  getConflicts: (ref) => api.get(`/intelligence/investigations/${ref}/conflicts`).then((r) => r.data),
  cancelInvestigation: (ref, reason) => api.post(`/intelligence/investigations/${ref}/cancel`, { reason: reason || undefined }).then((r) => r.data),

  outletAnalysis: (outletId, windowDays = 30) =>
    api.get(`/intelligence/outlets/${outletId}/analysis`, { params: { window_days: windowDays } }).then((r) => r.data),
  marketingAnalysis: (outletId) =>
    api.get("/intelligence/marketing/analysis", { params: outletId ? { outlet_id: outletId } : {} }).then((r) => r.data),

  generateDecisionReport: (ref) => api.post(`/intelligence/investigations/${ref}/decision-report`).then((r) => r.data),
  listDecisionReports: (params = {}) => api.get("/intelligence/decision-reports", { params }).then((r) => r.data),
  getDecisionReport: (ref) => api.get(`/intelligence/decision-reports/${ref}`).then((r) => r.data),

  listOutcomes: (params = {}) => api.get("/intelligence/outcomes", { params }).then((r) => r.data),
  createOutcome: (payload) => api.post("/intelligence/outcomes", payload).then((r) => r.data),
  evaluateOutcome: (id, payload = {}) => api.post(`/intelligence/outcomes/${id}/evaluate`, payload).then((r) => r.data),

  autonomyStatus: () => api.get("/intelligence/autonomy/status").then((r) => r.data),
  setEmergencySwitch: (isHalted, reason) =>
    api.post("/intelligence/autonomy/emergency-switch", { is_halted: isHalted, reason }).then((r) => r.data),
  upsertPolicy: (payload) => api.post("/intelligence/autonomy/policies", payload).then((r) => r.data),
  simulateAction: (payload) => api.post("/intelligence/autonomy/simulate", payload).then((r) => r.data),
};
