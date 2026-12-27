import { createContext, useContext, useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAuth } from "./AuthContext";
import { wsClient } from "../services/wsClient";
import { agentService } from "../services/agentService";

const LiveEventsContext = createContext({
  status: "offline", // connected | connecting | offline
  lastUpdated: null,
  activeConnections: 0,
  events: [],
});

export function LiveEventsProvider({ children }) {
  const { isAuthenticated } = useAuth();
  const queryClient = useQueryClient();
  const [status, setStatus] = useState("offline");
  const [lastUpdated, setLastUpdated] = useState(null);
  const [activeConnections, setActiveConnections] = useState(0);
  const [events, setEvents] = useState([]);

  useEffect(() => {
    const token = localStorage.getItem("access_token");
    if (!isAuthenticated || !token) {
      wsClient.disconnect();
      return undefined;
    }

    let hasConnectedOnce = false;
    const unsubStatus = wsClient.onStatusChange((next) => {
      setStatus(next);
      // Hydrate recent persisted events from DB on connect/reconnect as source of truth.
      if (next === "connected") {
        if (hasConnectedOnce) {
          // Catch up any domain changes missed while disconnected.
          [
            "agents", "alerts", "notifications", "recommendations",
            "approvals", "actions", "workflows", "audit-trail", "integrations",
            "outlets", "sales", "inventory", "staff", "marketing", "audits", "ai", "intelligence", "operations",
          ].forEach((key) => {
            queryClient.invalidateQueries({ queryKey: [key] });
          });
        }
        hasConnectedOnce = true;

        agentService.events({ limit: 20 }).then((rows) => {
          if (!Array.isArray(rows) || rows.length === 0) return;
          setEvents((prev) => {
            const seen = new Set(prev.map((e) => e.event_id).filter(Boolean));
            const merged = [...prev];
            for (const row of rows) {
              if (!seen.has(row.event_id)) {
                merged.push({
                  event_id: row.event_id,
                  event_type: row.event_type,
                  source: row.source,
                  outlet_id: row.outlet_id,
                  correlation_id: row.correlation_id,
                  timestamp: row.created_at,
                  payload: row.payload || {},
                });
                seen.add(row.event_id);
              }
            }
            merged.sort((a, b) => new Date(b.timestamp || 0).getTime() - new Date(a.timestamp || 0).getTime());
            return merged.slice(0, 40);
          });
        }).catch(() => {});
      }
    });

    const unsubEvents = wsClient.subscribe("*", (msg) => {
      const type = msg?.event_type || "";
      setLastUpdated(new Date());

      if (type === "system.connected" || type === "system.heartbeat") {
        if (typeof msg.payload?.active_connections === "number") {
          setActiveConnections(msg.payload.active_connections);
        }
        return;
      }
      if (type === "system.pong" || type === "system.error") return;

      setEvents((prev) => {
        if (msg.event_id && prev.some((e) => e.event_id === msg.event_id)) return prev;
        return [msg, ...prev].slice(0, 40);
      });

      // Targeted React Query cache invalidation driven by real committed backend events
      if (type.startsWith("agent.")) {
        queryClient.invalidateQueries({ queryKey: ["agents"] });
      }
      if (type.startsWith("workflow.")) {
        queryClient.invalidateQueries({ queryKey: ["agents", "workflows"] });
        queryClient.invalidateQueries({ queryKey: ["workflows"] });
        queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
      }
      if (type.startsWith("approval.")) {
        queryClient.invalidateQueries({ queryKey: ["approvals"] });
        queryClient.invalidateQueries({ queryKey: ["workflows"] });
        queryClient.invalidateQueries({ queryKey: ["actions"] });
        queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
      }
      if (type.startsWith("action.")) {
        queryClient.invalidateQueries({ queryKey: ["actions"] });
        queryClient.invalidateQueries({ queryKey: ["workflows"] });
        queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
        if (type === "action.execution_completed" || type === "action.compensated") {
          queryClient.invalidateQueries({ queryKey: ["inventory"] });
          queryClient.invalidateQueries({ queryKey: ["staff"] });
          queryClient.invalidateQueries({ queryKey: ["recommendations"] });
        }
      }
      if (type.startsWith("correlation.")) {
        queryClient.invalidateQueries({ queryKey: ["agents", "correlations"] });
      }
      if (type === "alert.created" || type === "alert.updated") {
        queryClient.invalidateQueries({ queryKey: ["alerts"] });
      }
      if (type.startsWith("recommendation.")) {
        queryClient.invalidateQueries({ queryKey: ["recommendations"] });
        queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
      }
      if (type === "notification.created" || type === "notification.updated") {
        queryClient.invalidateQueries({ queryKey: ["notifications"] });
      }
      if (type === "sale.recorded" || type === "data.imported") {
        queryClient.invalidateQueries({ queryKey: ["sales"] });
        queryClient.invalidateQueries({ queryKey: ["outlets"] });
        queryClient.invalidateQueries({ queryKey: ["ai"] });
      }
      if (type === "inventory.updated" || type === "inventory.low_stock") {
        queryClient.invalidateQueries({ queryKey: ["inventory"] });
        queryClient.invalidateQueries({ queryKey: ["ai"] });
      }
      if (type === "attendance.marked" || type === "leave.decided" || type === "shift.updated") {
        queryClient.invalidateQueries({ queryKey: ["staff"] });
      }
      if (type === "campaign.updated") {
        queryClient.invalidateQueries({ queryKey: ["marketing"] });
      }
      if (type.startsWith("audit.")) {
        queryClient.invalidateQueries({ queryKey: ["audits"] });
      }
      if (type.startsWith("connector.")) {
        queryClient.invalidateQueries({ queryKey: ["integrations"] });
        queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
        if (type === "connector.sync_completed" || type === "connector.sync_partially_completed") {
          queryClient.invalidateQueries({ queryKey: ["inventory"] });
        }
      }
      if (
        type.startsWith("investigation.") ||
        type.startsWith("finding.") ||
        type.startsWith("conflict.") ||
        type.startsWith("decision.") ||
        type.startsWith("autonomy.")
      ) {
        queryClient.invalidateQueries({ queryKey: ["intelligence"] });
        queryClient.invalidateQueries({ queryKey: ["audit-trail"] });
      }
      if (type.startsWith("operations.") || type.startsWith("agent.")) {
        queryClient.invalidateQueries({ queryKey: ["operations"] });
      }
    });

    wsClient.connect(token);

    return () => {
      unsubStatus();
      unsubEvents();
      wsClient.disconnect();
    };
  }, [isAuthenticated, queryClient]);

  return (
    <LiveEventsContext.Provider value={{ status, lastUpdated, activeConnections, events }}>
      {children}
    </LiveEventsContext.Provider>
  );
}

export function useLiveEvents() {
  return useContext(LiveEventsContext);
}
