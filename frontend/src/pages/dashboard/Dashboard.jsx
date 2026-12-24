import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  RefreshCw, Wand2, Download, DollarSign, ShoppingCart, TrendingUp, Building2,
  Bell, HeartPulse, Users, Megaphone, ShieldCheck, PieChart as PieIcon, Boxes, AlertTriangle,
} from "lucide-react";
import {
  LineChart, Line, AreaChart, Area, BarChart, Bar,
  XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer,
} from "recharts";

import { PageHeader } from "../../components/common/PageHeader";
import { KPICard } from "../../components/common/KPICard";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { AISummaryBanner } from "../../components/ai/AIInsightCard";
import { ChartTooltip } from "../../components/charts/ChartTooltip";
import { CardSkeleton, ErrorState, EmptyState } from "../../components/common/States";

import { outletService, salesService } from "../../services/outletService";
import { aiService, alertService } from "../../services/aiService";
import { staffService, marketingService, auditService } from "../../services/staffMarketingAuditService";
import { useLiveEvents } from "../../context/LiveEventsContext";
import { compactCurrency } from "../../utils/formatters";

const REGION_COLORS = { South: "#3b82f6", North: "#8b5cf6", East: "#06b6d4", West: "#f59e0b" };
const SEVERITY_TONE = { critical: "danger", high: "warning", medium: "info", low: "success" };

export default function Dashboard() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { status: liveStatus, lastUpdated, events: liveEvents } = useLiveEvents();

  const summaryQ = useQuery({ queryKey: ["ai", "executive-summary"], queryFn: aiService.executiveSummary });
  const rankingQ = useQuery({ queryKey: ["outlets", "ranking"], queryFn: () => outletService.ranking(30) });
  const outletsQ = useQuery({ queryKey: ["outlets", "list"], queryFn: () => outletService.list() });
  const trendQ = useQuery({ queryKey: ["sales", "trend", "Monthly"], queryFn: () => salesService.trend({ period: "Monthly" }) });
  const alertsQ = useQuery({ queryKey: ["alerts", "unread"], queryFn: () => alertService.list({ unread_only: true }) });
  const profitTrendQ = useQuery({ queryKey: ["ai", "profit-trend"], queryFn: () => aiService.profitTrend({}) });
  const categoryQ = useQuery({ queryKey: ["sales", "category-performance"], queryFn: () => salesService.categoryPerformance({}) });
  const staffPerfQ = useQuery({ queryKey: ["staff", "performance", "all"], queryFn: () => staffService.performance() });
  const campaignsQ = useQuery({ queryKey: ["marketing", "campaigns", "all"], queryFn: () => marketingService.listCampaigns() });
  const complianceQ = useQuery({ queryKey: ["audits", "compliance-trend"], queryFn: auditService.complianceTrend });

  const outlets = rankingQ.data || [];
  const totalRevenue = summaryQ.data?.total_revenue ?? outlets.reduce((s, o) => s + o.revenue, 0);
  const totalOrders = outlets.reduce((s, o) => s + o.orders, 0);
  const revenueGrowth = summaryQ.data?.revenue_growth_percent ?? (
    outlets.length ? Number((outlets.reduce((s, o) => s + o.growth_percent, 0) / outlets.length).toFixed(1)) : 0
  );
  const avgHealth = summaryQ.data?.overall_health_score ?? (
    outlets.length ? Math.round(outlets.reduce((s, o) => s + o.health_score, 0) / outlets.length) : 0
  );
  const profitMargin = summaryQ.data?.profit_margin_percent;
  const inventoryIssues = summaryQ.data?.inventory_issues_count;

  const regionMap = {};
  (outletsQ.data || []).forEach((o) => {
    const kpi = outlets.find((r) => r.outlet_id === o.id);
    if (!kpi) return;
    if (!regionMap[o.region]) regionMap[o.region] = { region: o.region, revenue: 0, health: 0, count: 0 };
    regionMap[o.region].revenue += kpi.revenue;
    regionMap[o.region].health += kpi.health_score;
    regionMap[o.region].count += 1;
  });
  const regionalPerformance = Object.values(regionMap).map((r) => ({ ...r, health: Math.round(r.health / r.count) }));

  const avgStaffScore = staffPerfQ.data?.length
    ? Math.round(staffPerfQ.data.reduce((s, e) => s + e.performance_score, 0) / staffPerfQ.data.length) : null;
  const avgCampaignRoi = campaignsQ.data?.length
    ? (campaignsQ.data.reduce((s, c) => s + c.roi_percent, 0) / campaignsQ.data.length).toFixed(1) : null;
  const avgCompliance = complianceQ.data?.length
    ? Math.round(complianceQ.data.reduce((s, c) => s + c.compliance_score, 0) / complianceQ.data.length) : null;

  const refreshAll = () => {
    queryClient.invalidateQueries({ queryKey: ["ai"] });
    queryClient.invalidateQueries({ queryKey: ["outlets"] });
    queryClient.invalidateQueries({ queryKey: ["sales"] });
    queryClient.invalidateQueries({ queryKey: ["alerts"] });
    queryClient.invalidateQueries({ queryKey: ["staff"] });
    queryClient.invalidateQueries({ queryKey: ["marketing"] });
    queryClient.invalidateQueries({ queryKey: ["audits"] });
  };

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={liveStatus === "connected" ? `LIVE STREAM CONNECTED · ${liveEvents.length} RECENT EVENT(S)${lastUpdated ? ` · UPDATED ${lastUpdated.toLocaleTimeString("en-IN")}` : ""}` : "EXECUTIVE OVERVIEW · LIVE DATA"}
        title="Franchise Executive Dashboard"
        subtitle="Network-wide view across sales, inventory, workforce, marketing, and compliance."
        actions={
          <>
            <button
              onClick={() => navigate("/app/intelligence")}
              className="flex items-center gap-1.5 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-blue-600 to-purple-600 shadow-md shadow-blue-500/25"
            >
              <Wand2 size={15} /> AI Analysis
            </button>
            <button
              onClick={() => navigate("/app/reports")}
              className="flex items-center gap-1.5 px-4 py-2 rounded-xl text-sm font-medium border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
            >
              <Download size={15} /> Export Report
            </button>
            <button
              onClick={refreshAll}
              aria-label="Refresh dashboard"
              className="p-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
            >
              <RefreshCw size={15} />
            </button>
          </>
        }
      />

      {summaryQ.isLoading && <CardSkeleton />}
      {summaryQ.isError && <ErrorState message="Couldn't load the AI executive summary." onRetry={summaryQ.refetch} />}
      {summaryQ.data && (
        <AISummaryBanner
          text={summaryQ.data.summary}
          badges={[
            `Best: ${summaryQ.data.best_outlet.name}`,
            `Watch: ${summaryQ.data.worst_outlet.name}`,
            `Margin: ${summaryQ.data.profit_margin_percent ?? 0}%`,
            `Critical outlets: ${summaryQ.data.critical_outlet_count}`,
          ]}
        />
      )}

      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-4">
        <KPICard label="Total Revenue (30d)" value={compactCurrency(totalRevenue)} icon={DollarSign} color="#3b82f6" trend={`${revenueGrowth >= 0 ? "+" : ""}${revenueGrowth}%`} up={revenueGrowth >= 0} />
        <KPICard label="Total Sales" value={totalOrders.toLocaleString("en-IN")} icon={ShoppingCart} color="#8b5cf6" trend="30d" />
        <KPICard label="Active Outlets" value={outlets.length} icon={Building2} color="#06b6d4" trend="live" />
        <KPICard label="Profit Margin" value={profitMargin != null ? `${profitMargin}%` : "—"} icon={TrendingUp} color="#10b981" trend="30d actual" up={(profitMargin ?? 0) >= 0} />
        <KPICard label="Network Health" value={`${avgHealth}/100`} icon={HeartPulse} color="#ec4899" trend="composite" />
        <KPICard label="Unread Alerts" value={alertsQ.data?.length ?? "—"} icon={Bell} color="#f59e0b" trend="live" up={(alertsQ.data?.length ?? 0) === 0} />
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <GlassCard className="p-4 flex items-center gap-3 cursor-pointer hover:border-amber-300 dark:hover:border-amber-500/40 transition-colors" onClick={() => navigate("/app/inventory")}>
          <div className="w-10 h-10 rounded-xl bg-amber-50 dark:bg-amber-500/10 flex items-center justify-center shrink-0">
            <Boxes size={18} className="text-amber-500" />
          </div>
          <div>
            <p className="text-[11px] text-slate-400">Low / Out-of-Stock SKUs</p>
            <p className="text-lg font-bold text-slate-900 dark:text-white">{inventoryIssues ?? "—"}</p>
          </div>
        </GlassCard>
        <GlassCard className="p-4 flex items-center gap-3 cursor-pointer hover:border-blue-300 dark:hover:border-blue-500/40 transition-colors" onClick={() => navigate("/app/staff")}>
          <div className="w-10 h-10 rounded-xl bg-blue-50 dark:bg-blue-500/10 flex items-center justify-center shrink-0">
            <Users size={18} className="text-blue-500" />
          </div>
          <div>
            <p className="text-[11px] text-slate-400">Employee Performance (avg)</p>
            <p className="text-lg font-bold text-slate-900 dark:text-white">{avgStaffScore != null ? `${avgStaffScore}/100` : "—"}</p>
          </div>
        </GlassCard>
        <GlassCard className="p-4 flex items-center gap-3 cursor-pointer hover:border-purple-300 dark:hover:border-purple-500/40 transition-colors" onClick={() => navigate("/app/marketing")}>
          <div className="w-10 h-10 rounded-xl bg-purple-50 dark:bg-purple-500/10 flex items-center justify-center shrink-0">
            <Megaphone size={18} className="text-purple-500" />
          </div>
          <div>
            <p className="text-[11px] text-slate-400">Marketing ROI (avg)</p>
            <p className="text-lg font-bold text-slate-900 dark:text-white">{avgCampaignRoi != null ? `${avgCampaignRoi}%` : "—"}</p>
          </div>
        </GlassCard>
        <GlassCard className="p-4 flex items-center gap-3 cursor-pointer hover:border-emerald-300 dark:hover:border-emerald-500/40 transition-colors" onClick={() => navigate("/app/audit")}>
          <div className="w-10 h-10 rounded-xl bg-emerald-50 dark:bg-emerald-500/10 flex items-center justify-center shrink-0">
            <ShieldCheck size={18} className="text-emerald-500" />
          </div>
          <div>
            <p className="text-[11px] text-slate-400">Audit Compliance (avg)</p>
            <p className="text-lg font-bold text-slate-900 dark:text-white">{avgCompliance != null ? `${avgCompliance}/100` : "—"}</p>
          </div>
        </GlassCard>
      </div>

      <GlassCard className="p-5">
        <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Revenue Trend</h2>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Monthly revenue across all outlets in scope</p>
        {trendQ.isLoading ? (
          <CardSkeleton />
        ) : trendQ.isError ? (
          <ErrorState message="Couldn't load the sales trend." onRetry={trendQ.refetch} />
        ) : trendQ.data.length === 0 ? (
          <EmptyState title="No sales trend data yet" />
        ) : (
          <ResponsiveContainer width="100%" height={280}>
            <LineChart data={trendQ.data} margin={{ left: -10, right: 10 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="currentColor" className="text-slate-200 dark:text-slate-800" vertical={false} />
              <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#94a3b8" }} axisLine={false} tickLine={false} />
              <YAxis tick={{ fontSize: 11, fill: "#94a3b8" }} axisLine={false} tickLine={false} tickFormatter={(v) => compactCurrency(v)} width={60} />
              <Tooltip content={<ChartTooltip prefix="₹" />} />
              <Line type="monotone" dataKey="revenue" name="Revenue" stroke="#3b82f6" strokeWidth={3} dot={{ r: 3 }} activeDot={{ r: 6 }} />
            </LineChart>
          </ResponsiveContainer>
        )}
      </GlassCard>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Profit Trend</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Revenue, cost, and profit by month</p>
          {profitTrendQ.isLoading ? <CardSkeleton /> : profitTrendQ.isError ? (
            <ErrorState message="Couldn't load profit trend." onRetry={profitTrendQ.refetch} />
          ) : profitTrendQ.data.length === 0 ? <EmptyState title="Not enough sales history yet" /> : (
            <ResponsiveContainer width="100%" height={240}>
              <AreaChart data={profitTrendQ.data} margin={{ left: -10, right: 10 }}>
                <defs>
                  <linearGradient id="profitFill" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stopColor="#10b981" stopOpacity={0.35} /><stop offset="100%" stopColor="#10b981" stopOpacity={0} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="currentColor" className="text-slate-200 dark:text-slate-800" vertical={false} />
                <XAxis dataKey="label" tick={{ fontSize: 11, fill: "#94a3b8" }} axisLine={false} tickLine={false} />
                <YAxis tick={{ fontSize: 11, fill: "#94a3b8" }} axisLine={false} tickLine={false} tickFormatter={(v) => compactCurrency(v)} width={60} />
                <Tooltip content={<ChartTooltip prefix="₹" />} />
                <Area type="monotone" dataKey="profit" name="Profit" stroke="#10b981" strokeWidth={2} fill="url(#profitFill)" />
              </AreaChart>
            </ResponsiveContainer>
          )}
        </GlassCard>

        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Category Performance</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Revenue by product category, last 30 days</p>
          {categoryQ.isLoading ? <CardSkeleton /> : categoryQ.isError ? (
            <ErrorState message="Couldn't load category performance." onRetry={categoryQ.refetch} />
          ) : categoryQ.data.length === 0 ? <EmptyState title="No category data yet" /> : (
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={categoryQ.data} margin={{ left: -10, right: 10 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="currentColor" className="text-slate-200 dark:text-slate-800" vertical={false} />
                <XAxis dataKey="category" tick={{ fontSize: 11, fill: "#94a3b8" }} axisLine={false} tickLine={false} />
                <YAxis tick={{ fontSize: 11, fill: "#94a3b8" }} axisLine={false} tickLine={false} tickFormatter={(v) => compactCurrency(v)} width={60} />
                <Tooltip content={<ChartTooltip prefix="₹" />} />
                <Bar dataKey="revenue" name="Revenue" fill="#8b5cf6" radius={[4, 4, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </GlassCard>
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
        <GlassCard className="xl:col-span-2 p-5">
          <div className="flex items-center gap-2 mb-1">
            <PieIcon size={16} className="text-blue-500" />
            <h2 className="font-semibold text-slate-900 dark:text-white">Regional Performance</h2>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Revenue and average health score by region</p>
          {(!outletsQ.data || !rankingQ.data) ? <CardSkeleton /> : regionalPerformance.length === 0 ? <EmptyState title="No regional data yet" /> : (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {regionalPerformance.map((r) => (
                <div key={r.region} className="rounded-xl border border-slate-200 dark:border-slate-800 p-4">
                  <div className="flex items-center gap-2 mb-2">
                    <span className="w-2.5 h-2.5 rounded-full" style={{ background: REGION_COLORS[r.region] || "#94a3b8" }} />
                    <p className="text-sm font-medium text-slate-800 dark:text-slate-100">{r.region}</p>
                    <span className="text-[11px] text-slate-400 ml-auto">{r.count} outlets</span>
                  </div>
                  <p className="text-lg font-bold text-slate-900 dark:text-white">{compactCurrency(r.revenue)}</p>
                  <p className="text-[11px] text-slate-400">Avg Health {r.health}/100</p>
                </div>
              ))}
            </div>
          )}
        </GlassCard>

        <GlassCard className="p-5">
          <div className="flex items-center justify-between mb-1">
            <div className="flex items-center gap-2">
              <AlertTriangle size={16} className="text-amber-500" />
              <h2 className="font-semibold text-slate-900 dark:text-white">Critical Alerts</h2>
            </div>
            <button onClick={() => navigate("/app/settings")} className="text-xs text-blue-600 dark:text-blue-400 hover:underline">View all</button>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-3">Latest unread operational alerts</p>
          {alertsQ.isLoading ? <CardSkeleton /> : alertsQ.isError ? (
            <ErrorState message="Couldn't load alerts." onRetry={alertsQ.refetch} />
          ) : (alertsQ.data || []).length === 0 ? (
            <EmptyState title="All clear" subtitle="No unread alerts right now." />
          ) : (
            <div className="space-y-2 max-h-[220px] overflow-y-auto pr-1">
              {alertsQ.data.slice(0, 5).map((a) => (
                <div key={a.id} className="rounded-lg border border-slate-100 dark:border-slate-800 p-2.5">
                  <div className="flex items-center gap-2 mb-1">
                    <StatusBadge label={a.severity} tone={SEVERITY_TONE[a.severity] || "info"} />
                    <span className="text-[10px] text-slate-400 capitalize">{a.type.replace(/_/g, " ")}</span>
                  </div>
                  <p className="text-xs text-slate-700 dark:text-slate-300 line-clamp-2">{a.message}</p>
                </div>
              ))}
            </div>
          )}
        </GlassCard>
      </div>
    </div>
  );
}
