import api from "./api";

export const approvalService = {
  inbox: () => api.get("/approvals/inbox").then((r) => r.data),
  list: (params = {}) => api.get("/approvals", { params }).then((r) => r.data),
  detail: (id) => api.get(`/approvals/${id}`).then((r) => r.data),
  history: (id) => api.get(`/approvals/${id}/history`).then((r) => r.data),
  approve: (id, { comments, expected_version } = {}) =>
    api.post(`/approvals/${id}/approve`, { comments: comments || undefined, expected_version }).then((r) => r.data),
  reject: (id, { comments, expected_version }) =>
    api.post(`/approvals/${id}/reject`, { comments, expected_version }).then((r) => r.data),
  cancel: (id, reason) =>
    api.post(`/approvals/${id}/cancel`, { reason: reason || undefined }).then((r) => r.data),
  escalate: (id, reason) =>
    api.post(`/approvals/${id}/escalate`, { reason: reason || undefined }).then((r) => r.data),
  policies: (params = {}) => api.get("/approvals/policies", { params }).then((r) => r.data),
  createPolicy: (payload) => api.post("/approvals/policies", payload).then((r) => r.data),
  updatePolicy: (id, payload) => api.put(`/approvals/policies/${id}`, payload).then((r) => r.data),
};
