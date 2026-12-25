/**
 * Reusable WebSocket client for FranchiseOps AI real-time event streaming.
 *
 * Features:
 * - Single shared connection with JWT auth
 * - Exponential backoff + jitter reconnection (skips retry on 4401/4429)
 * - Heartbeat ping every 25s
 * - Duplicate event suppression by `event_id`
 * - Listener subscription map with clean unsubscribe callbacks
 */

function buildWsUrl(token) {
  const apiBase = import.meta.env.VITE_API_BASE_URL;
  if (apiBase && /^https?:\/\//i.test(apiBase)) {
    const u = new URL(apiBase);
    const proto = u.protocol === "https:" ? "wss:" : "ws:";
    const cleanPath = u.pathname.replace(/\/$/, "");
    return `${proto}//${u.host}${cleanPath}/ws/live?token=${encodeURIComponent(token)}`;
  }
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}/api/v1/ws/live?token=${encodeURIComponent(token)}`;
}

class LiveWebSocketClient {
  constructor() {
    this.ws = null;
    this.status = "offline"; // connected | connecting | offline
    this.listeners = new Map(); // eventType | "*" -> Set<fn>
    this.statusListeners = new Set();
    this.seenIds = new Set();
    this.seenOrder = [];
    this.maxSeen = 250;
    this.retryCount = 0;
    this.reconnectTimer = null;
    this.heartbeatTimer = null;
    this.manualClose = false;
    this.activeToken = null;
  }

  _setStatus(next) {
    if (this.status === next) return;
    this.status = next;
    this.statusListeners.forEach((fn) => fn(next));
  }

  onStatusChange(fn) {
    this.statusListeners.add(fn);
    fn(this.status);
    return () => this.statusListeners.delete(fn);
  }

  subscribe(eventType, handler) {
    if (!this.listeners.has(eventType)) {
      this.listeners.set(eventType, new Set());
    }
    this.listeners.get(eventType).add(handler);
    return () => {
      const set = this.listeners.get(eventType);
      if (set) {
        set.delete(handler);
        if (set.size === 0) this.listeners.delete(eventType);
      }
    };
  }

  _dispatch(msg) {
    if (msg?.event_id) {
      if (this.seenIds.has(msg.event_id)) return;
      this.seenIds.add(msg.event_id);
      this.seenOrder.push(msg.event_id);
      if (this.seenOrder.length > this.maxSeen) {
        const oldest = this.seenOrder.shift();
        this.seenIds.delete(oldest);
      }
    }
    const exact = this.listeners.get(msg.event_type);
    if (exact) exact.forEach((fn) => fn(msg));
    const wild = this.listeners.get("*");
    if (wild) wild.forEach((fn) => fn(msg));
  }

  _clearTimers() {
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.heartbeatTimer) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
  }

  connect(token) {
    if (!token) {
      this.disconnect();
      return;
    }
    if (this.ws && this.activeToken === token && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    this.manualClose = false;
    this.activeToken = token;
    this._clearTimers();
    this._setStatus("connecting");

    let ws;
    try {
      ws = new WebSocket(buildWsUrl(token));
    } catch {
      this._setStatus("offline");
      return;
    }
    this.ws = ws;

    ws.onopen = () => {
      this.retryCount = 0;
      this._setStatus("connected");
      this.heartbeatTimer = setInterval(() => {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
          this.ws.send(JSON.stringify({ type: "ping" }));
        }
      }, 25000);
    };

    ws.onmessage = (evt) => {
      try {
        const msg = JSON.parse(evt.data);
        this._dispatch(msg);
      } catch {
        // ignore malformed frames
      }
    };

    ws.onerror = () => {
      this._setStatus("offline");
    };

    ws.onclose = (evt) => {
      this._clearTimers();
      this.ws = null;
      this._setStatus("offline");
      if (this.manualClose || evt.code === 4401 || evt.code === 4429) return;
      const baseDelay = Math.min(30000, 1000 * Math.pow(2, this.retryCount));
      const jitter = Math.floor(Math.random() * 400);
      this.retryCount += 1;
      this.reconnectTimer = setTimeout(() => {
        if (!this.manualClose && this.activeToken) {
          this.connect(this.activeToken);
        }
      }, baseDelay + jitter);
    };
  }

  disconnect() {
    this.manualClose = true;
    this.activeToken = null;
    this._clearTimers();
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      this.ws.close();
    }
    this.ws = null;
    this._setStatus("offline");
  }
}

export const wsClient = new LiveWebSocketClient();
