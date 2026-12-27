import api from "./api";

export const orchestrationService = {
  health: () => api.get("/orchestration/health").then((r) => r.data),
  agents: () => api.get("/orchestration/agents").then((r) => r.data),
  listRuns: (params = {}) => api.get("/orchestration/runs", { params }).then((r) => r.data),
  getRun: (runRef) => api.get(`/orchestration/runs/${runRef}`).then((r) => r.data),
  createRun: (payload) => api.post("/orchestration/runs", payload).then((r) => r.data),
  executeRun: (runRef) => api.post(`/orchestration/runs/${runRef}/execute`).then((r) => r.data),
  cancelRun: (runRef, reason) =>
    api.post(`/orchestration/runs/${runRef}/cancel`, { reason: reason || undefined }).then((r) => r.data),
  getTasks: (runRef) => api.get(`/orchestration/runs/${runRef}/tasks`).then((r) => r.data),
  getResults: (runRef) => api.get(`/orchestration/runs/${runRef}/results`).then((r) => r.data),
  getConflicts: (runRef) => api.get(`/orchestration/runs/${runRef}/conflicts`).then((r) => r.data),
  // Phase 7.2 — Human Conflict Resolution, Reanalysis & Controlled Action Proposals
  actionTypes: () => api.get("/orchestration/action-types").then((r) => r.data),
  getConflictResolution: (runRef, conflictRef) =>
    api.get(`/orchestration/runs/${runRef}/conflicts/${conflictRef}/resolution`).then((r) => r.data),
  resolveConflict: (runRef, conflictRef, payload) =>
    api.post(`/orchestration/runs/${runRef}/conflicts/${conflictRef}/resolve`, payload).then((r) => r.data),
  reanalyzeConflict: (runRef, conflictRef, payload) =>
    api.post(`/orchestration/runs/${runRef}/conflicts/${conflictRef}/reanalyze`, payload).then((r) => r.data),
  getResolutions: (runRef) => api.get(`/orchestration/runs/${runRef}/resolutions`).then((r) => r.data),
  createProposal: (runRef, payload) =>
    api.post(`/orchestration/runs/${runRef}/proposals`, payload).then((r) => r.data),
  getProposals: (runRef) => api.get(`/orchestration/runs/${runRef}/proposals`).then((r) => r.data),
  getProposal: (proposalRef) => api.get(`/orchestration/proposals/${proposalRef}`).then((r) => r.data),
  // Phase 7.3 — Agent Collaboration & Delegation
  delegationPolicies: () => api.get("/orchestration/collaboration/policies").then((r) => r.data),
  getCollaboration: (runRef) => api.get(`/orchestration/runs/${runRef}/collaboration`).then((r) => r.data),
  createDelegation: (runRef, payload) =>
    api.post(`/orchestration/runs/${runRef}/delegations`, payload).then((r) => r.data),
  acceptDelegation: (delegRef, executeNow = true) =>
    api.post(`/orchestration/delegations/${delegRef}/accept`, { execute_now: executeNow }).then((r) => r.data),
  rejectDelegation: (delegRef, reason) =>
    api.post(`/orchestration/delegations/${delegRef}/reject`, { reason }).then((r) => r.data),
  // Phase 7.4 — Adaptive Learning & Feedback
  learningFeedback: (params = {}) => api.get("/orchestration/learning/feedback", { params }).then((r) => r.data),
  submitFeedback: (payload) => api.post("/orchestration/learning/feedback", payload).then((r) => r.data),
  verifyFeedback: (uid, payload) => api.post(`/orchestration/learning/feedback/${uid}/verify`, payload).then((r) => r.data),
  learningOutcomes: (params = {}) => api.get("/orchestration/learning/outcomes", { params }).then((r) => r.data),
  recordOutcome: (payload) => api.post("/orchestration/learning/outcomes", payload).then((r) => r.data),
  verifyOutcome: (uid, payload) => api.post(`/orchestration/learning/outcomes/${uid}/verify`, payload).then((r) => r.data),
  learningEvaluations: (params = {}) => api.get("/orchestration/learning/evaluations", { params }).then((r) => r.data),
  runEvaluation: (payload) => api.post("/orchestration/learning/evaluations", payload).then((r) => r.data),
  learningProfiles: (params = {}) => api.get("/orchestration/learning/profiles", { params }).then((r) => r.data),
  proposeProfile: (payload) => api.post("/orchestration/learning/profiles/propose", payload).then((r) => r.data),
  approveProfile: (uid, reason) => api.post(`/orchestration/learning/profiles/${uid}/approve`, { reason }).then((r) => r.data),
  rejectProfile: (uid, reason) => api.post(`/orchestration/learning/profiles/${uid}/reject`, { reason }).then((r) => r.data),
  rollbackProfile: (uid, reason) => api.post(`/orchestration/learning/profiles/${uid}/rollback`, { reason }).then((r) => r.data),
  learningAudit: (params = {}) => api.get("/orchestration/learning/audit", { params }).then((r) => r.data),
  // Phase 7.5 — Risk-Aware Autonomous Execution
  autonomyStatus: (params = {}) => api.get("/orchestration/autonomy/status", { params }).then((r) => r.data),
  autonomyDecisions: (params = {}) => api.get("/orchestration/autonomy/decisions", { params }).then((r) => r.data),
  autonomyPolicies: () => api.get("/orchestration/autonomy/policies").then((r) => r.data),
  toggleAutonomyPolicy: (key, isEnabled, reason) =>
    api.post(`/orchestration/autonomy/policies/${key}/toggle`, { is_enabled: isEnabled, reason }).then((r) => r.data),
  emergencyStop: (active, reason) =>
    api.post("/orchestration/autonomy/controls/emergency-stop", { active, reason }).then((r) => r.data),
  setApprovalOnlyMode: (active, reason) =>
    api.post("/orchestration/autonomy/controls/approval-only", { active, reason }).then((r) => r.data),
  resumeAutonomy: (reason) =>
    api.post("/orchestration/autonomy/controls/resume", { active: false, reason }).then((r) => r.data),
  autonomyAudit: (params = {}) => api.get("/orchestration/autonomy/audit", { params }).then((r) => r.data),
  // Phase 7.6 — Agent Performance Evaluation & Governance
  governanceOverview: () => api.get("/orchestration/governance/overview").then((r) => r.data),
  governanceEvaluations: (params = {}) => api.get("/orchestration/governance/evaluations", { params }).then((r) => r.data),
  runGovernanceEvaluation: (payload) => api.post("/orchestration/governance/evaluations", payload).then((r) => r.data),
  governanceRequests: (params = {}) => api.get("/orchestration/governance/requests", { params }).then((r) => r.data),
  createGovernanceRequest: (payload) => api.post("/orchestration/governance/requests", payload).then((r) => r.data),
  approveGovernanceRequest: (uid, reason) =>
    api.post(`/orchestration/governance/requests/${uid}/approve`, { reason }).then((r) => r.data),
  rejectGovernanceRequest: (uid, reason) =>
    api.post(`/orchestration/governance/requests/${uid}/reject`, { reason }).then((r) => r.data),
  updateGovernanceState: (agentKey, payload) =>
    api.post(`/orchestration/governance/states/${agentKey}`, payload).then((r) => r.data),
  governanceAudit: (params = {}) => api.get("/orchestration/governance/audit", { params }).then((r) => r.data),
};
