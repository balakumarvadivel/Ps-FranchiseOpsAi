import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw, Megaphone, TrendingUp, TrendingDown, Users, Wallet, Plus } from "lucide-react";
import {
  PieChart, Pie, Cell, BarChart, Bar, XAxis, YAxis, CartesianGrid, ResponsiveContainer, Tooltip,
} from "recharts";

import { PageHeader } from "../../components/common/PageHeader";
import { KPICard } from "../../components/common/KPICard";
import { GlassCard } from "../../components/common/GlassCard";
import { DataTable } from "../../components/common/DataTable";
import { ChartTooltip } from "../../components/charts/ChartTooltip";
import { CardSkeleton, ErrorState, EmptyState } from "../../components/common/States";

import { marketingService } from "../../services/staffMarketingAuditService";
import { intelligenceService } from "../../services/intelligenceService";
import { outletService } from "../../services/outletService";
import { useAuth } from "../../context/AuthContext";
import { useToast } from "../../context/ToastContext";
import { compactCurrency } from "../../utils/formatters";

const SEGMENT_COLORS = { VIP: "#8b5cf6", Regular: "#3b82f6", New: "#10b981", "At-risk": "#f43f5e", Occasional: "#94a3b8" };

export default function MarketingAgent() {
  const { user } = useAuth();
  const canCreate = ["admin", "regional_manager"].includes(user?.role);
  const queryClient = useQueryClient();
  const toast = useToast();

  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState({
    name: "", channel: "social", campaign_type: "promotional", outlet_id: "",
    start_date: "", end_date: "", budget: "", ad_cost: "0",
  });

  const campaignsQ = useQuery({ queryKey: ["marketing", "campaigns"], queryFn: () => marketingService.listCampaigns() });
  const bestWorstQ = useQuery({ queryKey: ["marketing", "best-worst"], queryFn: () => marketingService.bestWorst() });
  const segmentsQ = useQuery({ queryKey: ["marketing", "segments"], queryFn: () => marketingService.segments() });
  const budgetQ = useQuery({ queryKey: ["marketing", "budget-optimization"], queryFn: marketingService.budgetOptimization, retry: false });
  const outletsQ = useQuery({ queryKey: ["outlets", "list"], queryFn: () => outletService.list(), enabled: canCreate });
  const mktIntelQ = useQuery({ queryKey: ["intelligence", "marketing-analysis"], queryFn: () => intelligenceService.marketingAnalysis() });

  const createMutation = useMutation({
    mutationFn: () => marketingService.createCampaign({
      name: form.name,
      channel: form.channel,
      campaign_type: form.campaign_type,
      outlet_id: form.outlet_id ? Number(form.outlet_id) : null,
      start_date: form.start_date,
      end_date: form.end_date || null,
      budget: Number(form.budget),
      ad_cost: Number(form.ad_cost || 0),
    }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["marketing"] });
      toast.success("Campaign created.");
      setShowForm(false);
      setForm({ name: "", channel: "social", campaign_type: "promotional", outlet_id: "", start_date: "", end_date: "", budget: "", ad_cost: "0" });
    },
  });

  const campaigns = campaignsQ.data || [];
  const totalBudget = campaigns.reduce((s, c) => s + c.budget, 0);
  const totalRevenue = campaigns.reduce((s, c) => s + c.revenue_generated, 0);
  const avgRoi = campaigns.length ? (campaigns.reduce((s, c) => s + c.roi_percent, 0) / campaigns.length).toFixed(1) : 0;

  const channelMap = {};
  campaigns.forEach((c) => {
    if (!channelMap[c.channel]) channelMap[c.channel] = { channel: c.channel, budget: 0, revenue: 0, count: 0, roiSum: 0 };
    channelMap[c.channel].budget += c.budget;
    channelMap[c.channel].revenue += c.revenue_generated;
    channelMap[c.channel].roiSum += c.roi_percent;
    channelMap[c.channel].count += 1;
  });
  const channelData = Object.values(channelMap).map((ch) => ({
    channel: ch.channel,
    revenue: Math.round(ch.revenue),
    budget: Math.round(ch.budget),
    avg_roi: Number((ch.roiSum / ch.count).toFixed(1)),
  }));

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="AI AGENT · MARKETING"
        title="Marketing Agent"
        subtitle="Track campaign ROI, compare channels, segment customers, and get AI-driven budget optimization recommendations."
        actions={
          <>
            {canCreate && (
              <button
                onClick={() => setShowForm((s) => !s)}
                className="flex items-center gap-1.5 px-4 py-2 rounded-xl text-sm font-medium text-white bg-gradient-to-r from-blue-600 to-purple-600 shadow-md shadow-blue-500/25"
              >
                <Plus size={15} /> New Campaign
              </button>
            )}
            <button
              onClick={() => queryClient.invalidateQueries({ queryKey: ["marketing"] })}
              aria-label="Refresh marketing"
              className="p-2.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-white/70 dark:bg-slate-900/60 hover:bg-slate-50 dark:hover:bg-slate-800"
            >
              <RefreshCw size={15} />
            </button>
          </>
        }
      />

      {canCreate && showForm && (
        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-4">Create Campaign</h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-3">
            <input placeholder="Campaign name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })}
              className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2 sm:col-span-2" />
            <select value={form.channel} onChange={(e) => setForm({ ...form, channel: e.target.value })}
              className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2">
              <option value="social">Social</option>
              <option value="email">Email</option>
              <option value="in-store">In-store</option>
              <option value="print">Print</option>
            </select>
            <select value={form.campaign_type} onChange={(e) => setForm({ ...form, campaign_type: e.target.value })}
              className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2">
              <option value="promotional">Promotional</option>
              <option value="seasonal">Seasonal</option>
              <option value="loyalty">Loyalty</option>
              <option value="launch">Launch</option>
            </select>
            <select value={form.outlet_id} onChange={(e) => setForm({ ...form, outlet_id: e.target.value })}
              className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2">
              {user?.role === "admin" && <option value="">Network-wide</option>}
              {(outletsQ.data || []).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
            </select>
            <input type="date" value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })}
              className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2" />
            <input type="number" min={1} placeholder="Budget (₹)" value={form.budget} onChange={(e) => setForm({ ...form, budget: e.target.value })}
              className="text-xs rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-2.5 py-2" />
            <button
              onClick={() => createMutation.mutate()}
              disabled={!form.name || !form.start_date || !form.budget || createMutation.isPending}
              className="text-xs font-medium py-2 rounded-lg text-white bg-gradient-to-r from-blue-600 to-purple-600 disabled:opacity-50"
            >
              {createMutation.isPending ? "Creating..." : "Create Campaign"}
            </button>
          </div>
        </GlassCard>
      )}

      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <KPICard label="Total Campaign Budget" value={compactCurrency(totalBudget)} icon={Wallet} color="#3b82f6" trend="live" />
        <KPICard label="Revenue Generated" value={compactCurrency(totalRevenue)} icon={TrendingUp} color="#10b981" trend="live" />
        <KPICard label="Average ROI" value={`${avgRoi}%`} icon={Megaphone} color="#8b5cf6" trend="across campaigns" />
        <KPICard label="Active Campaigns" value={campaigns.filter((c) => c.status === "active").length} icon={Users} color="#f59e0b" trend="live" />
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-4">Best / Poor Campaign (AI)</h2>
          {bestWorstQ.isLoading ? <CardSkeleton /> : (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {bestWorstQ.data?.best && (
                <div className="rounded-xl border border-emerald-200 dark:border-emerald-500/20 bg-emerald-50/60 dark:bg-emerald-500/5 p-4">
                  <p className="text-xs font-medium text-emerald-700 dark:text-emerald-400 mb-1 flex items-center gap-1"><TrendingUp size={12} /> Best campaign</p>
                  <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">{bestWorstQ.data.best.name}</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{bestWorstQ.data.best.roi_percent}% ROI · {bestWorstQ.data.best.channel}</p>
                </div>
              )}
              {bestWorstQ.data?.worst && (
                <div className="rounded-xl border border-rose-200 dark:border-rose-500/20 bg-rose-50/60 dark:bg-rose-500/5 p-4">
                  <p className="text-xs font-medium text-rose-700 dark:text-rose-400 mb-1 flex items-center gap-1"><TrendingDown size={12} /> Poor campaign</p>
                  <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">{bestWorstQ.data.worst.name}</p>
                  <p className="text-xs text-slate-500 dark:text-slate-400 mt-1">{bestWorstQ.data.worst.roi_percent}% ROI · {bestWorstQ.data.worst.channel}</p>
                </div>
              )}
            </div>
          )}

          {budgetQ.data && (
            <div className="mt-4 rounded-xl bg-gradient-to-br from-blue-50 to-purple-50 dark:from-blue-500/10 dark:to-purple-500/10 border border-blue-100 dark:border-blue-500/20 p-4">
              <p className="text-xs font-medium text-blue-700 dark:text-blue-300 mb-1">AI Budget Optimization</p>
              <p className="text-xs text-slate-600 dark:text-slate-300">
                Shift ~{budgetQ.data.suggested_shift_percent}% of budget from <b>{budgetQ.data.move_budget_from}</b> ({budgetQ.data.from_roi_percent}% ROI)
                to <b>{budgetQ.data.move_budget_to}</b> ({budgetQ.data.to_roi_percent}% ROI). {budgetQ.data.reason}
              </p>
            </div>
          )}
        </GlassCard>

        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Customer Segmentation (AI)</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Rule-based RFM segmentation from live customer data</p>
          {segmentsQ.isLoading ? <CardSkeleton /> : segmentsQ.data?.length === 0 ? <EmptyState title="No customer data yet" /> : (
            <div className="flex items-center gap-4">
              <ResponsiveContainer width="50%" height={160}>
                <PieChart>
                  <Tooltip />
                  <Pie data={segmentsQ.data} dataKey="customer_count" nameKey="segment" innerRadius={40} outerRadius={70} paddingAngle={3}>
                    {(segmentsQ.data || []).map((s, i) => <Cell key={i} fill={SEGMENT_COLORS[s.segment] || "#94a3b8"} />)}
                  </Pie>
                </PieChart>
              </ResponsiveContainer>
              <div className="space-y-1.5 text-xs flex-1">
                {(segmentsQ.data || []).map((s) => (
                  <div key={s.segment} className="flex items-center justify-between">
                    <span className="flex items-center gap-1.5"><span className="w-2 h-2 rounded-full" style={{ background: SEGMENT_COLORS[s.segment] || "#94a3b8" }} />{s.segment}</span>
                    <span className="font-medium text-slate-700 dark:text-slate-200">{s.customer_count}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
        </GlassCard>
      </div>

      {channelData.length > 0 && (
        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Channel Comparison</h2>
          <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Budget vs revenue generated across marketing channels</p>
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={channelData} margin={{ left: -10, right: 10 }}>
              <CartesianGrid strokeDasharray="3 3" stroke="currentColor" className="text-slate-200 dark:text-slate-800" vertical={false} />
              <XAxis dataKey="channel" tick={{ fontSize: 11, fill: "#94a3b8" }} axisLine={false} tickLine={false} />
              <YAxis tick={{ fontSize: 11, fill: "#94a3b8" }} axisLine={false} tickLine={false} tickFormatter={(v) => compactCurrency(v)} width={60} />
              <Tooltip content={<ChartTooltip prefix="₹" />} />
              <Bar dataKey="budget" name="Budget" fill="#94a3b8" radius={[4, 4, 0, 0]} />
              <Bar dataKey="revenue" name="Revenue" fill="#3b82f6" radius={[4, 4, 0, 0]} />
            </BarChart>
          </ResponsiveContainer>
        </GlassCard>
      )}

      <GlassCard className="p-5">
        <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Campaign Dashboard</h2>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">All campaigns, ranked by ROI</p>
        {campaignsQ.isLoading ? <CardSkeleton /> : campaignsQ.isError ? (
          <ErrorState message="Couldn't load campaigns." onRetry={campaignsQ.refetch} />
        ) : campaigns.length === 0 ? <EmptyState title="No campaigns yet" /> : (
          <DataTable
            searchKeys={["name", "channel"]}
            columns={[
              { key: "name", label: "Campaign", sortable: true },
              { key: "channel", label: "Channel", sortable: true },
              { key: "budget", label: "Budget", sortable: true, render: (r) => compactCurrency(r.budget) },
              { key: "revenue_generated", label: "Revenue", sortable: true, render: (r) => compactCurrency(r.revenue_generated) },
              { key: "leads", label: "Leads", sortable: true },
              { key: "conversion_rate_percent", label: "Conv. Rate", sortable: true, render: (r) => `${r.conversion_rate_percent}%` },
              { key: "roi_percent", label: "ROI %", sortable: true, render: (r) => `${r.roi_percent}%` },
              { key: "status", label: "Status" },
            ]}
            rows={campaigns}
          />
        )}
      </GlassCard>

      <GlassCard className="p-5">
        <h2 className="font-semibold text-slate-900 dark:text-white mb-1">Inventory-Aware Marketing Intelligence (Phase 4.8.3)</h2>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">Cross-checks active promotions against live stock availability (no fabricated attribution or conversions).</p>
        {mktIntelQ.isLoading ? <CardSkeleton /> : mktIntelQ.isError ? (
          <ErrorState message="Couldn't load inventory-aware marketing analysis." onRetry={mktIntelQ.refetch} />
        ) : mktIntelQ.data && (
          <div className="space-y-3 text-xs">
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                <p className="text-[11px] text-slate-400">Stock-Constrained Ratio</p>
                <p className="font-semibold text-slate-800 dark:text-slate-100">{mktIntelQ.data.inventory_context?.stockout_ratio_pct ?? 0}%</p>
              </div>
              <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                <p className="text-[11px] text-slate-400">Constrained Campaigns</p>
                <p className="font-semibold text-rose-600 dark:text-rose-400">{mktIntelQ.data.inventory_constrained_campaigns?.length || 0}</p>
              </div>
              <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                <p className="text-[11px] text-slate-400">Overstock Opportunities</p>
                <p className="font-semibold text-emerald-600 dark:text-emerald-400">{mktIntelQ.data.promotion_opportunities?.length || 0}</p>
              </div>
              <div className="rounded-xl border border-slate-200 dark:border-slate-800 p-3">
                <p className="text-[11px] text-slate-400">Data Completeness</p>
                <p className="font-semibold text-slate-800 dark:text-slate-100">{mktIntelQ.data.data_completeness ?? 0}%</p>
              </div>
            </div>
            {(mktIntelQ.data.inventory_constrained_campaigns || []).length > 0 && (
              <div className="rounded-lg border border-amber-200 dark:border-amber-500/30 bg-amber-50/50 dark:bg-amber-500/10 p-3">
                <p className="font-semibold text-amber-800 dark:text-amber-300 mb-1">Stock-Constraint Warnings</p>
                {mktIntelQ.data.inventory_constrained_campaigns.map((w) => (
                  <p key={w.campaign_id} className="text-amber-700 dark:text-amber-200">
                    • {w.campaign_name}: {w.oos_count} OOS / {w.low_stock_count} low-stock SKU(s) ({w.stockout_ratio_pct}% constrained)
                  </p>
                ))}
              </div>
            )}
          </div>
        )}
      </GlassCard>
    </div>
  );
}
