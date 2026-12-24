import api from "./api";

export const actionService = {
  registry: () => api.get("/actions/registry").then((r) => r.data),
  summary: () => api.get("/actions/summary").then((r) => r.data),
  list: (params = {}) => api.get("/actions", { params }).then((r) => r.data),
  detail: (id) => api.get(`/actions/${id}`).then((r) => r.data),
  executions: (id) => api.get(`/actions/${id}/executions`).then((r) => r.data),
  logs: (id) => api.get(`/actions/${id}/logs`).then((r) => r.data),
  poDrafts: (params = {}) => api.get("/actions/purchase-order-drafts", { params }).then((r) => r.data),
  create: (payload) => api.post("/actions", payload).then((r) => r.data),
  submit: (id) => api.post(`/actions/${id}/submit`).then((r) => r.data),
  execute: (id) => api.post(`/actions/${id}/execute`).then((r) => r.data),
  retry: (id) => api.post(`/actions/${id}/retry`).then((r) => r.data),
  cancel: (id, reason) => api.post(`/actions/${id}/cancel`, { reason: reason || undefined }).then((r) => r.data),
  compensate: (id, reason) => api.post(`/actions/${id}/compensate`, { reason: reason || undefined }).then((r) => r.data),
};
