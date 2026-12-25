import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Sun, Moon, Bell, ShieldCheck, RefreshCw, CheckCheck, CheckCircle2, Inbox } from "lucide-react";

import { PageHeader } from "../../components/common/PageHeader";
import { GlassCard } from "../../components/common/GlassCard";
import { StatusBadge } from "../../components/common/StatusBadge";
import { CardSkeleton, EmptyState, ErrorState } from "../../components/common/States";

import { useAuth } from "../../context/AuthContext";
import { useTheme } from "../../context/ThemeContext";
import { alertService, notificationService } from "../../services/aiService";
import { useToast } from "../../context/ToastContext";

const severityTone = { critical: "danger", high: "warning", medium: "info", low: "success" };
const notifStatusTone = { unread: "warning", read: "info", acknowledged: "info", resolved: "success" };
const SEVERITIES = ["all", "critical", "high", "medium", "low"];

export default function Settings() {
  const { user } = useAuth();
  const { dark, toggleTheme } = useTheme();
  const queryClient = useQueryClient();
  const toast = useToast();
  const [severityFilter, setSeverityFilter] = useState("all");

  const notifsQ = useQuery({
    queryKey: ["notifications", "all", severityFilter],
    queryFn: () => notificationService.list(severityFilter === "all" ? {} : { severity: severityFilter }),
  });
  const alertsQ = useQuery({ queryKey: ["alerts", "all"], queryFn: () => alertService.list({}) });

  const ackMutation = useMutation({
    mutationFn: notificationService.acknowledge,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const resolveMutation = useMutation({
    mutationFn: notificationService.resolve,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const readNotifMutation = useMutation({
    mutationFn: notificationService.markRead,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notifications"] }),
  });
  const readAllMutation = useMutation({
    mutationFn: notificationService.markAllRead,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["notifications"] });
      toast.success("All notifications marked as read.");
    },
  });

  const scanMutation = useMutation({
    mutationFn: alertService.scan,
    onSuccess: (data) => {
      queryClient.invalidateQueries({ queryKey: ["alerts"] });
      toast.success(data?.message || "Alert scan complete.");
    },
  });

  const markReadMutation = useMutation({
    mutationFn: alertService.markRead,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["alerts"] }),
  });

  return (
    <div className="space-y-6">
      <PageHeader eyebrow="ACCOUNT & NOTIFICATIONS" title="Settings & Notification Center" subtitle="Manage your profile, theme, real-time notifications, and alerts center." />

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-4">Profile</h2>
          <div className="flex items-center gap-4 mb-4">
            <div className="w-14 h-14 rounded-full bg-gradient-to-br from-blue-500 to-purple-600 flex items-center justify-center text-white text-lg font-semibold">
              {(user?.full_name || "U").split(" ").map((p) => p[0]).slice(0, 2).join("")}
            </div>
            <div>
              <p className="text-sm font-semibold text-slate-800 dark:text-slate-100">{user?.full_name}</p>
              <p className="text-xs text-slate-400">{user?.email}</p>
            </div>
          </div>
          <div className="flex items-center gap-2 text-xs">
            <ShieldCheck size={14} className="text-blue-500" />
            <span className="text-slate-500 dark:text-slate-400">Role:</span>
            <span className="font-medium text-slate-700 dark:text-slate-200 capitalize">{user?.role?.replace("_", " ")}</span>
          </div>
        </GlassCard>

        <GlassCard className="p-5">
          <h2 className="font-semibold text-slate-900 dark:text-white mb-4">Appearance</h2>
          <button onClick={toggleTheme}
            className="w-full flex items-center justify-between px-4 py-3 rounded-xl border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800">
            <span className="flex items-center gap-2 text-sm text-slate-700 dark:text-slate-200">
              {dark ? <Moon size={16} /> : <Sun size={16} />} {dark ? "Dark mode" : "Light mode"}
            </span>
            <span className="text-xs text-blue-600 dark:text-blue-400 font-medium">Toggle</span>
          </button>
        </GlassCard>
      </div>

      <GlassCard className="p-5">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div className="flex items-center gap-2">
            <Inbox size={16} className="text-purple-500" />
            <h2 className="font-semibold text-slate-900 dark:text-white">Real-Time Notification Center</h2>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <div className="flex gap-1">
              {SEVERITIES.map((s) => (
                <button
                  key={s}
                  onClick={() => setSeverityFilter(s)}
                  className={`px-2 py-1 rounded-md text-[11px] font-medium capitalize border ${
                    severityFilter === s
                      ? "border-blue-300 bg-blue-50 text-blue-600 dark:bg-blue-500/10 dark:border-blue-500/30 dark:text-blue-400"
                      : "border-slate-200 dark:border-slate-700 text-slate-500 dark:text-slate-400"
                  }`}
                >
                  {s}
                </button>
              ))}
            </div>
            <button
              onClick={() => readAllMutation.mutate()}
              disabled={readAllMutation.isPending}
              className="flex items-center gap-1 text-xs font-medium px-2.5 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800"
            >
              <CheckCheck size={12} /> Mark all read
            </button>
          </div>
        </div>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">
          Persisted notifications pushed immediately by agents over WebSocket after database commit
        </p>

        {notifsQ.isLoading ? <CardSkeleton /> : notifsQ.isError ? (
          <ErrorState message="Couldn't load notifications." onRetry={notifsQ.refetch} />
        ) : (notifsQ.data || []).length === 0 ? (
          <EmptyState title="No notifications yet" subtitle="High and critical agent signals appear here in real time." />
        ) : (
          <div className="space-y-2 max-h-[380px] overflow-y-auto pr-1">
            {notifsQ.data.map((n) => (
              <div key={n.id} className={`flex flex-wrap items-center gap-3 rounded-xl border p-3 ${n.status === "resolved" ? "border-slate-100 dark:border-slate-800 opacity-65" : "border-slate-200 dark:border-slate-700"}`}>
                <div className="flex-1 min-w-[200px]">
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge label={n.severity || "medium"} tone={severityTone[n.severity] || "info"} />
                    <StatusBadge label={n.status || (n.is_read ? "read" : "unread")} tone={notifStatusTone[n.status] || "info"} />
                    <span className="text-[11px] text-slate-400">{new Date(n.created_at).toLocaleString("en-IN")}</span>
                  </div>
                  <p className="text-sm font-medium text-slate-800 dark:text-slate-100 mt-1">{n.title}</p>
                  {n.message && <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">{n.message}</p>}
                </div>
                <div className="flex gap-1.5 shrink-0">
                  {!n.is_read && (
                    <button onClick={() => readNotifMutation.mutate(n.id)}
                      className="text-[11px] font-medium px-2 py-1 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800">
                      Read
                    </button>
                  )}
                  {n.status !== "acknowledged" && n.status !== "resolved" && (
                    <button onClick={() => ackMutation.mutate(n.id)}
                      className="text-[11px] font-medium px-2 py-1 rounded-lg border border-blue-200 dark:border-blue-500/30 text-blue-600 dark:text-blue-400">
                      Acknowledge
                    </button>
                  )}
                  {n.status !== "resolved" && (
                    <button onClick={() => resolveMutation.mutate(n.id)}
                      className="flex items-center gap-1 text-[11px] font-medium px-2 py-1 rounded-lg border border-emerald-200 dark:border-emerald-500/30 text-emerald-600">
                      <CheckCircle2 size={11} /> Resolve
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </GlassCard>

      <GlassCard className="p-5">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2">
            <Bell size={16} className="text-blue-500" />
            <h2 className="font-semibold text-slate-900 dark:text-white">Alerts Center</h2>
          </div>
          {user?.role === "admin" && (
            <button
              onClick={() => scanMutation.mutate()}
              disabled={scanMutation.isPending}
              className="flex items-center gap-1.5 text-xs font-medium px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800 disabled:opacity-60"
            >
              <RefreshCw size={12} /> {scanMutation.isPending ? "Scanning..." : "Run Alert Scan"}
            </button>
          )}
        </div>
        <p className="text-xs text-slate-500 dark:text-slate-400 mb-4">
          Low stock, expiring products, poor performance, staff shortages, overdue audits, and ending campaigns
        </p>

        {alertsQ.isLoading ? <CardSkeleton /> : alertsQ.isError ? (
          <ErrorState message="Couldn't load alerts." onRetry={alertsQ.refetch} />
        ) : (alertsQ.data || []).length === 0 ? (
          <EmptyState title="No alerts right now" subtitle="Run an alert scan to check for new issues." />
        ) : (
          <div className="space-y-2 max-h-[420px] overflow-y-auto pr-1">
            {alertsQ.data.map((a) => (
              <div key={a.id} className={`flex items-center gap-3 rounded-xl border p-3 ${a.is_read ? "border-slate-100 dark:border-slate-800 opacity-60" : "border-slate-200 dark:border-slate-700"}`}>
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <StatusBadge label={a.severity} tone={severityTone[a.severity] || "info"} />
                    <span className="text-[11px] text-slate-400 capitalize">{a.type.replace(/_/g, " ")}</span>
                  </div>
                  <p className="text-sm text-slate-700 dark:text-slate-200 mt-1">{a.message}</p>
                </div>
                {!a.is_read && (
                  <button onClick={() => markReadMutation.mutate(a.id)}
                    className="text-xs font-medium px-2.5 py-1 rounded-lg border border-slate-200 dark:border-slate-700 hover:bg-slate-50 dark:hover:bg-slate-800 shrink-0">
                    Mark read
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </GlassCard>
    </div>
  );
}
