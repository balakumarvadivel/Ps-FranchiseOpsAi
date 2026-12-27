import api from "./api";

export const predictiveService = {
  coverage: (params = {}) => api.get("/predictive/data/coverage", { params }).then((r) => r.data),
  features: (params = {}) => api.get("/predictive/features", { params }).then((r) => r.data),
  datasets: (params = {}) => api.get("/predictive/datasets", { params }).then((r) => r.data),
  createDataset: (payload) => api.post("/predictive/datasets", payload).then((r) => r.data),
  datasetDetail: (id) => api.get(`/predictive/datasets/${id}`).then((r) => r.data),
  versionDetail: (datasetId, versionId, rowLimit = 50) =>
    api
      .get(`/predictive/datasets/${datasetId}/versions/${versionId}`, { params: { row_limit: rowLimit } })
      .then((r) => r.data),
  validateQuality: (payload) => api.post("/predictive/quality/validate", payload).then((r) => r.data),
  qualityReports: (params = {}) => api.get("/predictive/quality/reports", { params }).then((r) => r.data),
  evaluations: (params = {}) => api.get("/predictive/evaluation", { params }).then((r) => r.data),
  forecasts: (params = {}) => api.get("/predictive/forecasts", { params }).then((r) => r.data),
  generateForecast: (payload) => api.post("/predictive/forecasts", payload).then((r) => r.data),
  forecastPoints: (id) => api.get(`/predictive/forecasts/${id}/points`).then((r) => r.data),
  forecastComparison: (id) => api.get(`/predictive/forecasts/${id}/comparison`).then((r) => r.data),
  evaluateForecastModels: (payload) => api.post("/predictive/forecasts/evaluate", payload).then((r) => r.data),
  demandForecasts: (params = {}) => api.get("/predictive/demand", { params }).then((r) => r.data),
  generateDemandForecast: (payload) => api.post("/predictive/demand", payload).then((r) => r.data),
  demandDetail: (id) => api.get(`/predictive/demand/${id}`).then((r) => r.data),
  inventoryRisks: (params = {}) => api.get("/predictive/inventory-risk", { params }).then((r) => r.data),
  runForecastEvaluations: (payload = {}) => api.post("/predictive/forecast-evaluations/run", payload).then((r) => r.data),
  forecastEvaluations: (params = {}) => api.get("/predictive/forecast-evaluations", { params }).then((r) => r.data),
  forecastPerformance: (params = {}) => api.get("/predictive/forecast-performance", { params }).then((r) => r.data),
  forecastPerformanceCompare: (params = {}) => api.get("/predictive/forecast-performance/compare", { params }).then((r) => r.data),
  forecastGovernance: (params = {}) => api.get("/predictive/forecast-governance", { params }).then((r) => r.data),
  forecastDrift: (params = {}) => api.get("/predictive/forecast-drift", { params }).then((r) => r.data),
  prescriptiveSummary: (params = {}) => api.get("/predictive/prescriptive/recommendations/summary", { params }).then((r) => r.data),
  prescriptiveRecs: (params = {}) => api.get("/predictive/prescriptive/recommendations", { params }).then((r) => r.data),
  generatePrescriptiveRecs: (payload = {}) => api.post("/predictive/prescriptive/recommendations/generate", payload).then((r) => r.data),
  transitionPrescriptiveRec: (id, payload) => api.post(`/predictive/prescriptive/recommendations/${id}/transition`, payload).then((r) => r.data),
  runScenario: (payload) => api.post("/predictive/prescriptive/scenarios/run", payload).then((r) => r.data),
  scenarios: (params = {}) => api.get("/predictive/prescriptive/scenarios", { params }).then((r) => r.data),
  outcomes: (params = {}) => api.get("/predictive/outcomes", { params }).then((r) => r.data),
  outcomeDetail: (id) => api.get(`/predictive/outcomes/${id}`).then((r) => r.data),
  startOutcome: (payload) => api.post("/predictive/outcomes/start", payload).then((r) => r.data),
  refreshOutcomes: (payload = {}) => api.post("/predictive/outcomes/refresh", payload).then((r) => r.data),
  recordOutcomeObservation: (id, payload) =>
    api.post(`/predictive/outcomes/${id}/observations`, payload).then((r) => r.data),
  outcomeComparison: (id) => api.get(`/predictive/outcomes/${id}/comparison`).then((r) => r.data),
  outcomeEffectiveness: (params = {}) => api.get("/predictive/outcomes/effectiveness", { params }).then((r) => r.data),
  sustainedHistory: (params = {}) => api.get("/predictive/outcomes/sustained/history", { params }).then((r) => r.data),
  evaluateSustainedImpact: (recId) =>
    api.post(`/predictive/recommendations/${recId}/sustained-impact/evaluate`).then((r) => r.data),
};
