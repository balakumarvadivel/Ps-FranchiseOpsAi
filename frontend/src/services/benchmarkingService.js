import api from "./api";

export const benchmarkingService = {
  getMethodology: () => api.get("/benchmarking/methodology").then((r) => r.data),
  listProfiles: () => api.get("/benchmarking/profiles").then((r) => r.data),
  createProfile: (payload) => api.post("/benchmarking/profiles", payload).then((r) => r.data),
  listRuns: (params = {}) => api.get("/benchmarking/runs", { params }).then((r) => r.data),
  createRun: (payload) => api.post("/benchmarking/runs", payload).then((r) => r.data),
  getRun: (runId) => api.get(`/benchmarking/runs/${runId}`).then((r) => r.data),
  compareOutlets: (runId, outletIds) =>
    api
      .get(`/benchmarking/runs/${runId}/compare`, {
        params: outletIds?.length ? { outlet_ids: outletIds.join(",") } : {},
      })
      .then((r) => r.data),
  getMetricBreakdown: (runId, metricKey) =>
    api.get(`/benchmarking/runs/${runId}/metrics/${metricKey}`).then((r) => r.data),
  listFindings: (runId, params = {}) =>
    api.get(`/benchmarking/runs/${runId}/findings`, { params }).then((r) => r.data),
  recommendFinding: (findingId) =>
    api.post(`/benchmarking/findings/${findingId}/recommend`).then((r) => r.data),
  triggerOrchestration: (runId) =>
    api.post(`/benchmarking/runs/${runId}/orchestrate`).then((r) => r.data),
  getTrends: (params = {}) => api.get("/benchmarking/trends", { params }).then((r) => r.data),
};
