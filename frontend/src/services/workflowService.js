import api from "./api";

export const workflowService = {
  definitions: (params = {}) => api.get("/workflows/definitions", { params }).then((r) => r.data),
  definitionDetail: (id) => api.get(`/workflows/definitions/${id}`).then((r) => r.data),
  createDefinition: (payload) => api.post("/workflows/definitions", payload).then((r) => r.data),
  toggleDefinition: (id, is_active) =>
    api.put(`/workflows/definitions/${id}/status`, { is_active }).then((r) => r.data),
  list: (params = {}) => api.get("/workflows", { params }).then((r) => r.data),
  detail: (id) => api.get(`/workflows/${id}`).then((r) => r.data),
  steps: (id) => api.get(`/workflows/${id}/steps`).then((r) => r.data),
  create: (payload) => api.post("/workflows", payload).then((r) => r.data),
  start: (id) => api.post(`/workflows/${id}/start`).then((r) => r.data),
  cancel: (id, reason) => api.post(`/workflows/${id}/cancel`, { reason: reason || undefined }).then((r) => r.data),
  retry: (id) => api.post(`/workflows/${id}/retry`).then((r) => r.data),
};
