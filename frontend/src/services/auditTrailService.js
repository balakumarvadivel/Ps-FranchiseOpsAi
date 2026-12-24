import api from "./api";

export const auditTrailService = {
  list: (params = {}) =>
    api.get("/audit-trail", { params }).then((r) => ({
      items: r.data,
      total: Number(r.headers["x-total-count"] ?? r.data?.length ?? 0),
    })),
};
