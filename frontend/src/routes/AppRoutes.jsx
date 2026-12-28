import { Suspense, lazy } from "react";
import { Routes, Route, Navigate } from "react-router-dom";

import { DashboardLayout } from "../components/layout/DashboardLayout";
import { ProtectedRoute } from "./ProtectedRoute";
import { CardSkeleton } from "../components/common/States";

const Login = lazy(() => import("../pages/auth/Login"));
const Register = lazy(() => import("../pages/auth/Register"));
const ForgotPassword = lazy(() => import("../pages/auth/ForgotPassword"));
const ResetPassword = lazy(() => import("../pages/auth/ResetPassword"));
const Dashboard = lazy(() => import("../pages/dashboard/Dashboard"));
const DataValidation = lazy(() => import("../pages/data-validation/DataValidation"));
const OutletAgent = lazy(() => import("../pages/outlet-agent/OutletAgent"));
const InventoryAgent = lazy(() => import("../pages/inventory-agent/InventoryAgent"));
const StaffAgent = lazy(() => import("../pages/staff-agent/StaffAgent"));
const MarketingAgent = lazy(() => import("../pages/marketing-agent/MarketingAgent"));
const AuditAgent = lazy(() => import("../pages/audit-agent/AuditAgent"));
const IntelligenceEngine = lazy(() => import("../pages/intelligence-engine/IntelligenceEngine"));
const Recommendations = lazy(() => import("../pages/recommendations/Recommendations"));
const Reports = lazy(() => import("../pages/reports/Reports"));
const Settings = lazy(() => import("../pages/settings/Settings"));
const Admin = lazy(() => import("../pages/admin/Admin"));
const AgentControlCenter = lazy(() => import("../pages/agent-control/AgentControlCenter"));
const Workflows = lazy(() => import("../pages/workflows/Workflows"));
const ApprovalInbox = lazy(() => import("../pages/approvals/ApprovalInbox"));
const ActionCenter = lazy(() => import("../pages/actions/ActionCenter"));
const AuditTrail = lazy(() => import("../pages/audit-trail/AuditTrail"));
const IntegrationCenter = lazy(() => import("../pages/integrations/IntegrationCenter"));
const OperationsCenter = lazy(() => import("../pages/operations/OperationsCenter"));
const PredictiveCenter = lazy(() => import("../pages/predictive/PredictiveCenter"));
const OrchestrationCenter = lazy(() => import("../pages/orchestration/OrchestrationCenter"));
const CrossOutletCenter = lazy(() => import("../pages/benchmarking/CrossOutletCenter"));
const PredictiveOptimizationCenter = lazy(() => import("../pages/optimization/PredictiveOptimizationCenter"));
const StrategicPlanningCenter = lazy(() => import("../pages/strategic-planning/StrategicPlanningCenter"));
const RevenueIntelligenceCenter = lazy(() => import("../pages/revenue-intelligence/RevenueIntelligenceCenter"));
const DecisionIntelligenceCenter = lazy(() => import("../pages/decision-intelligence/DecisionIntelligenceCenter"));
const EnterpriseGovernanceCenter = lazy(() => import("../pages/enterprise-governance/EnterpriseGovernanceCenter"));
const NotFound = lazy(() => import("../pages/NotFound"));

function PageFallback() {
  return (
    <div className="p-6 space-y-4">
      <CardSkeleton />
      <CardSkeleton />
    </div>
  );
}

export function AppRoutes() {
  return (
    <Suspense fallback={<PageFallback />}>
      <Routes>
        <Route path="/" element={<Navigate to="/app/dashboard" replace />} />
        <Route path="/login" element={<Login />} />
        <Route path="/register" element={<Register />} />
        <Route path="/forgot-password" element={<ForgotPassword />} />
        <Route path="/reset-password" element={<ResetPassword />} />

        <Route
          path="/app"
          element={
            <ProtectedRoute>
              <DashboardLayout />
            </ProtectedRoute>
          }
        >
          <Route index element={<Navigate to="dashboard" replace />} />
          <Route path="dashboard" element={<Dashboard />} />
          <Route path="agents" element={<AgentControlCenter />} />
          <Route path="workflows" element={<Workflows />} />
          <Route path="approvals" element={<ApprovalInbox />} />
          <Route path="actions" element={<ActionCenter />} />
          <Route path="audit-trail" element={<AuditTrail />} />
          <Route path="integrations" element={<IntegrationCenter />} />
          <Route path="operations" element={<OperationsCenter />} />
          <Route path="predictive" element={<PredictiveCenter />} />
          <Route path="orchestration" element={<OrchestrationCenter />} />
          <Route path="benchmarking" element={<CrossOutletCenter />} />
          <Route path="optimization" element={<PredictiveOptimizationCenter />} />
          <Route path="strategic-planning" element={<StrategicPlanningCenter />} />
          <Route path="revenue-intelligence" element={<RevenueIntelligenceCenter />} />
          <Route path="decision-intelligence" element={<DecisionIntelligenceCenter />} />
          <Route path="enterprise-governance" element={<EnterpriseGovernanceCenter />} />
          <Route path="data-validation" element={<DataValidation />} />
          <Route path="outlets" element={<OutletAgent />} />
          <Route path="inventory" element={<InventoryAgent />} />
          <Route path="staff" element={<StaffAgent />} />
          <Route path="marketing" element={<MarketingAgent />} />
          <Route path="audit" element={<AuditAgent />} />
          <Route path="intelligence" element={<IntelligenceEngine />} />
          <Route path="recommendations" element={<Recommendations />} />
          <Route path="reports" element={<Reports />} />
          <Route path="settings" element={<Settings />} />
          <Route
            path="admin"
            element={
              <ProtectedRoute allowedRoles={["admin", "regional_manager"]}>
                <Admin />
              </ProtectedRoute>
            }
          />
        </Route>

        <Route path="*" element={<NotFound />} />
      </Routes>
    </Suspense>
  );
}
