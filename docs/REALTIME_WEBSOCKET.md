# FranchiseOps AI — Real-Time WebSocket & Event Streaming

## 1. Architecture & Event Flow

```
Business Mutation (sales / inventory / staff / marketing / audit / data_validation)
  → Event Dispatcher (`dispatch_event`, persisted in `agent_events`, deduplicated, depth <= 3)
  → Subscribed Domain Agents (queued via `AgentContext.queue_event`)
  → DB Commit (`db.commit()`)
  → Post-Commit Broadcast (`ctx.flush_events()` → `RealtimeBroker.publish()`)
  → Authenticated WebSocket (`WS /api/v1/ws/live?token=<jwt>`)
  → Frontend `wsClient.js` → `LiveEventsContext.jsx` → Targeted React Query invalidation
```

**Commit-before-broadcast guarantee:** Agent-generated events (`agent.message`, `alert.created`, `workflow.created`, `correlation.created`, `workflow.updated`, `notification.created`) are buffered inside `AgentContext.pending_ws_events`. They are published **only** after `db.commit()` succeeds, and discarded on `db.rollback()`.

**Persisted source of truth:** On connect/reconnect, `LiveEventsContext` hydrates recent events from `GET /api/v1/agents/events?limit=20` instead of relying solely on the in-memory broker ring buffer.

## 2. Authentication, Authorization & Limits

- **Endpoint:** `WS /api/v1/ws/live?token=<JWT>`
- **Pre-accept JWT check:** Missing, expired, invalid, or deactivated user tokens are closed with code **`4401`** before `accept()`. *(Production note: because browser WebSockets cannot send `Authorization` headers, tokens are passed via `?token=<jwt>` — configure reverse proxies to strip query strings from access logs, or exchange for short-lived single-use WS tickets when scaling publicly.)*
- **Outlet/region & user scoping:** Each subscription stores `allowed_outlet_ids` (`None` = admin) and `user_id`. Both live delivery and `GET /api/v1/agents/realtime/status` (`broker.recent_events()`) filter by `outlet_id` **and** `target_user_id`.
- **Connection & inbound rate limits:** `MAX_CONNECTIONS_PER_USER = 5`, `MAX_TOTAL_CONNECTIONS = 200` (close code **`4429`**); inbound frames capped at `30` messages / `10s` per socket and `4096` bytes max.
- **Payload sanitization:** `sanitize_payload()` recursively removes keys matching `password`, `hashed_password`, `token`, `access_token`, `refresh_token`, `reset_token`, `dev_reset_token`, `secret`, `secret_key`, `api_key`, `authorization`, and `smtp_password`.

## 3. Standard Message Envelope

```json
{
  "event_id": "<hex-uuid>",
  "event_type": "inventory.low_stock",
  "source": "inventory",
  "outlet_id": 1,
  "correlation_id": "<hex-uuid>",
  "timestamp": "2026-12-20T15:30:00+00:00",
  "payload": { "product_id": 4, "quantity": 0, "warehouse_status": "out_of_stock" }
}
```

### Supported Business Event Types
`sale.recorded`, `inventory.updated`, `inventory.low_stock`, `attendance.marked`, `leave.decided`, `shift.updated`, `campaign.updated`, `audit.completed`, `audit.finding_added`, `audit.deadline_missed`, `data.imported`.

### System & Agent Event Types
`system.connected`, `system.heartbeat`, `system.pong`, `system.error`, `agent.started`, `agent.completed`, `agent.failed`, `agent.toggled`, `agent.message`, `correlation.created`, `correlation.updated`, `workflow.created`, `workflow.updated`, `recommendation.created`, `alert.created`, `alert.updated`, `notification.created`, `notification.updated`.

## 4. Reconnection Strategy (`frontend/src/services/wsClient.js`)

- Exponential backoff (`1s` → `30s` cap) with random `0–400ms` jitter.
- Does **not** retry on auth/limit close codes (`4401`, `4429`) or manual disconnect.
- Sends `{"type": "ping"}` every `25s`; server responds with `system.pong`.
- Suppresses duplicate frames by `event_id` (rolling 250-ID window).
- Falls back to `60s` alert/notification polling in `Navbar.jsx` only when WebSocket is disconnected.

## 5. Multi-Worker / Production Considerations

The default `RealtimeBroker` is in-process, which is suitable for single-instance deployments (e.g. a single Render web dyno). If scaling horizontally across multiple workers or replicas, replace `broker.publish()` with a shared **Redis Pub/Sub** channel so events committed on one worker reach WebSocket clients connected to another worker.

## 6. Local Testing

```bash
cd backend
pytest tests/test_phase3_realtime.py tests/test_agentic_platform.py -v
```
