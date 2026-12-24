"""
Real-Time WebSocket Event Broker
---------------------------------
Thread-safe pub/sub broker bridging synchronous FastAPI routes /
APScheduler jobs with connected async WebSocket clients.

Modes:
- `memory` (default): in-process fan-out suitable for single-worker local dev.
- `redis` (optional): attaches a Redis Pub/Sub fan-out transport so multiple
  Uvicorn/Gunicorn workers share every event without duplicate delivery.

Guarantees:
- Every subscriber stores `user_id` and `allowed_outlet_ids` (`None` = admin).
- Events carrying an `outlet_id` are delivered ONLY to authorized clients.
- Sensitive payload keys are stripped recursively before publishing.
- Bounded `event_id` deduplication prevents duplicate local broadcasts.
- Per-user and global connection caps protect against resource exhaustion.
- `AgentContext` queues events during a transaction and flushes them ONLY
  after `db.commit()` succeeds (commit-before-broadcast), avoiding phantom
  notifications on rollback.
- If Redis is configured but unavailable, the broker degrades gracefully to
  local delivery and reports `degraded=True` / `redis_connected=False` via
  `broker.status()` instead of falsely claiming multi-worker delivery works.
"""
import asyncio
import collections
import json
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional, Protocol

logger = logging.getLogger("franchiseops.realtime")

MAX_CONNECTIONS_PER_USER = 5
MAX_TOTAL_CONNECTIONS = 200
MAX_INBOUND_MESSAGE_BYTES = 4096

SENSITIVE_KEYS = frozenset({
    "password", "hashed_password", "token", "access_token", "refresh_token",
    "reset_token", "reset_token_hash", "dev_reset_token", "secret", "secret_key",
    "api_key", "authorization", "smtp_password",
})


def sanitize_payload(value: Any) -> Any:
    """Recursively strips sensitive keys so secrets can never leak over WS."""
    if isinstance(value, dict):
        return {
            k: sanitize_payload(v)
            for k, v in value.items()
            if str(k).lower() not in SENSITIVE_KEYS
        }
    if isinstance(value, list):
        return [sanitize_payload(item) for item in value]
    return value


class FanoutTransport(Protocol):
    """Cross-worker pub/sub adapter interface (e.g., Redis Pub/Sub)."""

    connected: bool
    last_error: Optional[str]

    def start(self, on_message: Callable[[dict[str, Any]], None]) -> None: ...
    def publish(self, envelope: dict[str, Any]) -> bool: ...
    def stop(self) -> None: ...


class RedisPubSubTransport:
    """
    Optional Redis Pub/Sub fan-out transport.

    Lazy-imports `redis` so local single-worker development never requires
    the package or a running Redis server. Handles disconnection, cleanup,
    and exponential-backoff reconnection in a dedicated daemon thread.
    """

    def __init__(
        self,
        redis_url: str,
        channel: str = "franchiseops:realtime:events",
        *,
        redis_module: Any = None,
        backoff_initial: float = 0.5,
        backoff_max: float = 15.0,
    ) -> None:
        self.redis_url = redis_url
        self.channel = channel
        self._redis_module = redis_module
        self._backoff_initial = backoff_initial
        self._backoff_max = backoff_max
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._pub_client: Any = None
        self._lock = threading.Lock()
        self.connected = False
        self.last_error: Optional[str] = None

    def _load_redis(self) -> Any:
        if self._redis_module is not None:
            return self._redis_module
        import redis  # optional dependency
        return redis

    def start(self, on_message: Callable[[dict[str, Any]], None]) -> None:
        if not self.redis_url:
            self.connected = False
            self.last_error = "REDIS_URL is not configured."
            logger.warning("Redis broker mode requested without REDIS_URL; running local-only.")
            return
        try:
            redis_mod = self._load_redis()
        except ImportError:
            self.connected = False
            self.last_error = "Optional 'redis' package is not installed."
            logger.warning("Optional 'redis' package missing; running local-only.")
            return

        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_subscriber,
            args=(redis_mod, on_message),
            name="franchiseops-redis-sub",
            daemon=True,
        )
        self._thread.start()

    def _run_subscriber(self, redis_mod: Any, on_message: Callable[[dict[str, Any]], None]) -> None:
        delay = self._backoff_initial
        while not self._stop_event.is_set():
            sub_client = None
            pubsub = None
            try:
                pub_client = redis_mod.from_url(self.redis_url, decode_responses=True, socket_timeout=5)
                sub_client = redis_mod.from_url(self.redis_url, decode_responses=True, socket_timeout=5)
                pub_client.ping()
                pubsub = sub_client.pubsub(ignore_subscribe_messages=True)
                pubsub.subscribe(self.channel)
                with self._lock:
                    self._pub_client = pub_client
                    self.connected = True
                    self.last_error = None
                delay = self._backoff_initial
                logger.info("Connected to Redis Pub/Sub channel '%s'", self.channel)

                while not self._stop_event.is_set():
                    raw = pubsub.get_message(timeout=1.0)
                    if not raw or raw.get("type") != "message":
                        continue
                    data = raw.get("data")
                    if not isinstance(data, str):
                        continue
                    try:
                        envelope = json.loads(data)
                    except json.JSONDecodeError:
                        logger.warning("Ignoring malformed JSON received on Redis channel '%s'", self.channel)
                        continue
                    if isinstance(envelope, dict):
                        on_message(envelope)
            except Exception as exc:
                with self._lock:
                    self.connected = False
                    self.last_error = str(exc)
                    self._pub_client = None
                if not self._stop_event.is_set():
                    logger.warning("Redis Pub/Sub disconnected (%s); retrying in %.1fs", exc, delay)
                    self._stop_event.wait(delay)
                    delay = min(self._backoff_max, delay * 2)
            finally:
                if pubsub is not None:
                    try:
                        pubsub.close()
                    except Exception as close_exc:
                        logger.debug("Ignoring Redis pubsub close error: %s", close_exc)
                if sub_client is not None:
                    try:
                        sub_client.close()
                    except Exception as close_exc:
                        logger.debug("Ignoring Redis subscriber close error: %s", close_exc)

    def publish(self, envelope: dict[str, Any]) -> bool:
        with self._lock:
            client = self._pub_client
            if not self.connected or client is None:
                return False
        try:
            client.publish(self.channel, json.dumps(envelope, default=str))
            return True
        except Exception as exc:
            with self._lock:
                self.connected = False
                self.last_error = str(exc)
                self._pub_client = None
            logger.warning("Redis publish failed (%s); falling back to local delivery.", exc)
            return False

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            pub = self._pub_client
            self._pub_client = None
            self.connected = False
        if pub is not None:
            try:
                pub.close()
            except Exception as close_exc:
                logger.debug("Ignoring Redis publisher close error: %s", close_exc)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None


@dataclass
class _ClientSubscription:
    client_id: str
    user_id: int
    role: str
    allowed_outlet_ids: Optional[list[int]]
    queue: asyncio.Queue
    loop: asyncio.AbstractEventLoop
    connected_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class RealtimeBroker:
    def __init__(
        self,
        max_per_user: int = MAX_CONNECTIONS_PER_USER,
        max_total: int = MAX_TOTAL_CONNECTIONS,
        mode: str = "memory",
        transport: Optional[FanoutTransport] = None,
    ) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._clients: dict[str, _ClientSubscription] = {}
        self._recent_events: list[tuple[Optional[int], dict[str, Any]]] = []
        self._max_recent = 100
        self._seen_event_ids: set[str] = set()
        self._seen_order: collections.deque[str] = collections.deque()
        self._max_seen = 1000
        self.max_per_user = max_per_user
        self.max_total = max_total
        self.worker_id = uuid.uuid4().hex[:8]
        self.mode = mode
        self._redis_url = ""
        self._channel = "franchiseops:realtime:events"
        self._transport: Optional[FanoutTransport] = transport

    def configure(self, mode: str = "memory", redis_url: str = "", channel: str = "franchiseops:realtime:events") -> None:
        normalized = (mode or "memory").strip().lower()
        if normalized not in ("memory", "redis"):
            logger.warning("Unknown REALTIME_BROKER_MODE '%s'; defaulting to 'memory'.", mode)
            normalized = "memory"
        self.mode = normalized
        self._redis_url = redis_url or ""
        self._channel = channel or "franchiseops:realtime:events"

    def attach_transport(self, transport: Optional[FanoutTransport], *, mode: str = "redis") -> None:
        self.stop()
        self._transport = transport
        self.mode = mode if transport is not None else "memory"

    def start(self) -> None:
        if self.mode == "redis":
            if self._transport is None:
                self._transport = RedisPubSubTransport(self._redis_url, self._channel)
            self._transport.start(self.receive_remote)

    def stop(self) -> None:
        if self._transport is not None:
            self._transport.stop()

    def status(self) -> dict[str, Any]:
        with self._lock:
            active = len(self._clients)
        if self.mode == "redis":
            redis_connected = bool(self._transport and self._transport.connected)
            last_error = self._transport.last_error if self._transport else "Redis transport not initialized."
            degraded = not redis_connected
            note = (
                f"Multi-worker Redis Pub/Sub active on '{self._channel}'."
                if redis_connected
                else f"Redis unavailable ({last_error or 'disconnected'}) — degraded to single-worker in-memory delivery."
            )
            return {
                "mode": "redis",
                "worker_id": self.worker_id,
                "active_connections": active,
                "redis_connected": redis_connected,
                "degraded": degraded,
                "note": note,
            }
        return {
            "mode": "memory",
            "worker_id": self.worker_id,
            "active_connections": active,
            "redis_connected": False,
            "degraded": False,
            "note": "In-memory single-worker broker active. Configure REALTIME_BROKER_MODE=redis and REDIS_URL for multi-worker fan-out.",
        }

    def can_accept(self, user_id: int) -> tuple[bool, str]:
        with self._lock:
            if len(self._clients) >= self.max_total:
                return False, "Server connection limit reached"
            user_conns = sum(1 for c in self._clients.values() if c.user_id == user_id)
            if user_conns >= self.max_per_user:
                return False, "Per-user connection limit reached"
        return True, ""

    def register(
        self,
        user_id: int,
        role: str,
        allowed_outlet_ids: Optional[list[int]],
        loop: asyncio.AbstractEventLoop,
    ) -> _ClientSubscription:
        sub = _ClientSubscription(
            client_id=uuid.uuid4().hex[:12],
            user_id=user_id,
            role=role,
            allowed_outlet_ids=list(allowed_outlet_ids) if allowed_outlet_ids is not None else None,
            queue=asyncio.Queue(maxsize=200),
            loop=loop,
        )
        with self._cond:
            self._clients[sub.client_id] = sub
            self._cond.notify_all()
        logger.info("WS client %s connected (user=%s, role=%s)", sub.client_id, user_id, role)
        return sub

    def unregister(self, client_id: str) -> None:
        with self._cond:
            removed = self._clients.pop(client_id, None)
            if removed:
                self._cond.notify_all()
        if removed:
            logger.info("WS client %s disconnected", client_id)

    def wait_for_active_count(self, expected: int, timeout: float = 2.0) -> bool:
        """Deterministically waits until active client count equals `expected`."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while len(self._clients) != expected:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(timeout=remaining)
            return True

    def active_count(self) -> int:
        with self._lock:
            return len(self._clients)

    def recent_events(
        self,
        allowed_outlet_ids: Optional[list[int]] = None,
        user_id: Optional[int] = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        with self._lock:
            entries = list(reversed(self._recent_events))
        allowed_set = set(allowed_outlet_ids) if allowed_outlet_ids is not None else None
        out: list[dict[str, Any]] = []
        for target_uid, event in entries:
            if target_uid is not None and (user_id is None or target_uid != user_id):
                continue
            oid = event.get("outlet_id")
            if allowed_set is not None and oid is not None and oid not in allowed_set:
                continue
            out.append(event)
            if len(out) >= limit:
                break
        return out

    def _is_authorized(self, sub: _ClientSubscription, outlet_id: Optional[int], target_user_id: Optional[int]) -> bool:
        if target_user_id is not None and sub.user_id != target_user_id:
            return False
        if outlet_id is None:
            return True
        if sub.allowed_outlet_ids is None:
            return True
        return outlet_id in sub.allowed_outlet_ids

    @staticmethod
    def _enqueue(queue: asyncio.Queue, message: dict[str, Any]) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(message)
        except asyncio.QueueFull:
            pass

    def _mark_seen(self, event_id: str) -> bool:
        """Returns True if `event_id` is new, False if already delivered locally."""
        with self._lock:
            if event_id in self._seen_event_ids:
                return False
            self._seen_event_ids.add(event_id)
            self._seen_order.append(event_id)
            while len(self._seen_order) > self._max_seen:
                oldest = self._seen_order.popleft()
                self._seen_event_ids.discard(oldest)
            return True

    def _deliver_local(self, message: dict[str, Any], target_user_id: Optional[int] = None) -> None:
        event_id = message.get("event_id")
        if event_id and not self._mark_seen(event_id):
            return
        with self._lock:
            self._recent_events.append((target_user_id, message))
            if len(self._recent_events) > self._max_recent:
                self._recent_events = self._recent_events[-self._max_recent:]
            clients = list(self._clients.values())

        outlet_id = message.get("outlet_id")
        for sub in clients:
            if not self._is_authorized(sub, outlet_id, target_user_id):
                continue
            try:
                running_loop = asyncio.get_running_loop()
            except RuntimeError:
                running_loop = None

            if running_loop is sub.loop:
                self._enqueue(sub.queue, message)
            else:
                try:
                    sub.loop.call_soon_threadsafe(self._enqueue, sub.queue, message)
                except RuntimeError:
                    pass

    def receive_remote(self, envelope: dict[str, Any]) -> None:
        """Handles an event received from a remote worker via Redis Pub/Sub."""
        if not isinstance(envelope, dict):
            return
        if envelope.get("origin_worker") == self.worker_id:
            return
        message = envelope.get("message")
        if not isinstance(message, dict) or "event_type" not in message:
            return
        sanitized_message = {
            **message,
            "payload": sanitize_payload(message.get("payload") or {}),
        }
        target_user_id = envelope.get("target_user_id")
        self._deliver_local(sanitized_message, target_user_id=target_user_id)

    def publish(
        self,
        event_type: str,
        payload: dict[str, Any],
        outlet_id: Optional[int] = None,
        source: str = "system",
        correlation_id: Optional[str] = None,
        target_user_id: Optional[int] = None,
        event_id: Optional[str] = None,
    ) -> dict[str, Any]:
        safe_payload = sanitize_payload(payload or {})
        message = {
            "event_id": event_id or uuid.uuid4().hex,
            "event_type": event_type,
            "source": source,
            "outlet_id": outlet_id,
            "correlation_id": correlation_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "payload": safe_payload,
        }
        self._deliver_local(message, target_user_id=target_user_id)

        if self._transport is not None and self.mode == "redis":
            envelope = {
                "origin_worker": self.worker_id,
                "target_user_id": target_user_id,
                "message": message,
            }
            self._transport.publish(envelope)

        return message

    def publish_batch(self, pending: list[dict[str, Any]]) -> int:
        """Publishes events buffered inside a transaction after commit succeeds."""
        for item in pending:
            self.publish(**item)
        return len(pending)


broker = RealtimeBroker()
