import asyncio
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.agents.base import AgentResult
from app.agents.runtime import AGENT_REGISTRY, ensure_agents_seeded, run_agent
from app.database import Base
from app.models.agents import AgentRecord
from app.models.ai import Alert, Notification
from app.models.user import Role, User
from app.services.notifications import build_dedup_key, create_notification_idempotent
from app.services.realtime import RealtimeBroker, RedisPubSubTransport, broker
import tests.conftest as cf


def _make_isolated_session_factory(tmp_path: Path):
    """
    Returns (SessionFactory, engine, dispose_fn) backed by independent connections.
    - Against PostgreSQL runs: uses the actual PostgreSQL engine directly.
    - Against in-memory SQLite (StaticPool): uses a temp file SQLite engine so
      multiple worker threads genuinely hold separate DB connections & txns.
    """
    if cf.engine.dialect.name != "sqlite" or not isinstance(cf.engine.pool, StaticPool):
        return cf.TestingSessionLocal, cf.engine, (lambda: None)

    db_file = tmp_path / "phase31_iso.db"
    iso_engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 15},
    )
    Base.metadata.create_all(bind=iso_engine)
    IsoSession = sessionmaker(autocommit=False, autoflush=False, bind=iso_engine)
    db = IsoSession()
    try:
        db.add(Role(name="admin", description="admin"))
        db.commit()
    finally:
        db.close()
    return IsoSession, iso_engine, iso_engine.dispose


def _ensure_user(SessionFactory, email: str) -> int:
    db = SessionFactory()
    try:
        existing = db.query(User).filter(User.email == email).first()
        if existing:
            return existing.id
        role = db.query(Role).filter(Role.name == "admin").first()
        if not role:
            role = Role(name="admin", description="admin")
            db.add(role)
            db.flush()
        u = User(
            full_name="Dedup Tester",
            email=email,
            hashed_password="not-a-real-password-hash",
            role_id=role.id,
            is_active=True,
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        return u.id
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 1. Agent timeout session isolation & concurrency
# ---------------------------------------------------------------------------

def test_timeout_with_late_worker_does_not_persist_or_broadcast(tmp_path, monkeypatch):
    IsoSession, _, dispose = _make_isolated_session_factory(tmp_path)
    published = []
    orig_publish = broker.publish
    monkeypatch.setattr(broker, "publish", lambda *a, **kw: published.append(a[0]))

    worker_finished = threading.Event()
    worker_saw_separate_session = {"ok": False}
    worker_saw_cancel = {"ok": False}
    orig_analyze = AGENT_REGISTRY["outlet_performance"].analyze

    caller_db = IsoSession()
    try:
        ensure_agents_seeded(caller_db)
        marker_msg = "LATE_WORKER_PHANTOM_ALERT"

        def slow_writing_analyze(ctx):
            worker_saw_separate_session["ok"] = (ctx.db is not caller_db)
            # Write & flush a row on worker's own isolated session before sleeping
            ctx.db.add(Alert(outlet_id=None, type="late_test", message=marker_msg, severity="high"))
            ctx.db.flush()
            ctx.queue_event("alert.created", {"message": marker_msg}, source="outlet_performance")
            time.sleep(0.35)
            worker_saw_cancel["ok"] = ctx.is_cancelled
            worker_finished.set()
            return AgentResult(summary="late success should never commit", alerts_created=1)

        monkeypatch.setattr(AGENT_REGISTRY["outlet_performance"], "analyze", slow_writing_analyze)
        ex = run_agent(
            caller_db, "outlet_performance",
            trigger_type="manual", max_retries=0, timeout_seconds=0.1,
        )
        assert ex.status == "failed"
        assert "timeout" in (ex.error_message or "").lower()
        assert ex.logs_json and len(ex.logs_json) >= 1

        # Wait for the late worker thread to finish executing and roll back
        assert worker_finished.wait(timeout=3.0), "late worker thread did not finish"
        time.sleep(0.1)

        assert worker_saw_separate_session["ok"] is True
        assert worker_saw_cancel["ok"] is True
        assert "alert.created" not in published
        assert "agent.completed" not in published
        assert "agent.failed" in published

        # Fresh session confirms phantom row was rolled back and never committed
        verify_db = IsoSession()
        try:
            phantom = verify_db.query(Alert).filter(Alert.message == marker_msg).all()
            assert phantom == []
        finally:
            verify_db.close()
    finally:
        monkeypatch.setattr(AGENT_REGISTRY["outlet_performance"], "analyze", orig_analyze)
        monkeypatch.setattr(broker, "publish", orig_publish)
        caller_db.close()
        dispose()


def test_agent_retry_after_timeout_succeeds_and_tracks_attempts(tmp_path, monkeypatch):
    IsoSession, _, dispose = _make_isolated_session_factory(tmp_path)
    orig_analyze = AGENT_REGISTRY["marketing"].analyze
    attempts = {"count": 0}
    lock = threading.Lock()
    db = IsoSession()
    try:
        ensure_agents_seeded(db)
        before_rec = db.query(AgentRecord).filter(AgentRecord.key == "marketing").one()
        before_ok = before_rec.successful_runs
        before_total = before_rec.total_runs

        def flaky(ctx):
            with lock:
                attempts["count"] += 1
                n = attempts["count"]
            if n == 1:
                time.sleep(0.35)
                ctx.check_cancelled()
                return AgentResult(summary="should be cancelled")
            return AgentResult(summary="recovered on attempt 2")

        monkeypatch.setattr(AGENT_REGISTRY["marketing"], "analyze", flaky)
        ex = run_agent(db, "marketing", trigger_type="manual", max_retries=1, timeout_seconds=0.12)
        assert ex.status == "succeeded"
        assert ex.attempt == 2
        assert ex.summary == "recovered on attempt 2"
        assert any("failed" in line.lower() for line in (ex.logs_json or []))

        db.expire_all()
        after_rec = db.query(AgentRecord).filter(AgentRecord.key == "marketing").one()
        assert after_rec.successful_runs == before_ok + 1
        assert after_rec.total_runs == before_total + 1
        assert after_rec.status == "idle"
    finally:
        monkeypatch.setattr(AGENT_REGISTRY["marketing"], "analyze", orig_analyze)
        db.close()
        dispose()


def test_concurrent_agent_executions_isolated_and_atomic_counters(tmp_path, monkeypatch):
    IsoSession, _, dispose = _make_isolated_session_factory(tmp_path)
    orig_analyze = AGENT_REGISTRY["workforce"].analyze
    db = IsoSession()
    try:
        ensure_agents_seeded(db)
        before = db.query(AgentRecord).filter(AgentRecord.key == "workforce").one()
        before_total = before.total_runs
        before_ok = before.successful_runs
    finally:
        db.close()

    def fast_agent(ctx):
        time.sleep(0.05)
        return AgentResult(summary=f"ok:{ctx.correlation_id[:6]}")

    monkeypatch.setattr(AGENT_REGISTRY["workforce"], "analyze", fast_agent)
    results = []
    errors = []
    res_lock = threading.Lock()

    def runner():
        s = IsoSession()
        try:
            ex = run_agent(s, "workforce", trigger_type="manual", max_retries=0, timeout_seconds=5.0)
            with res_lock:
                results.append(ex.status)
        except Exception as exc:
            with res_lock:
                errors.append(exc)
        finally:
            s.close()

    try:
        t1 = threading.Thread(target=runner)
        t2 = threading.Thread(target=runner)
        t1.start(); t2.start()
        t1.join(timeout=10); t2.join(timeout=10)

        assert errors == []
        assert results == ["succeeded", "succeeded"]

        verify_db = IsoSession()
        try:
            after = verify_db.query(AgentRecord).filter(AgentRecord.key == "workforce").one()
            assert after.total_runs == before_total + 2
            assert after.successful_runs == before_ok + 2
        finally:
            verify_db.close()
    finally:
        monkeypatch.setattr(AGENT_REGISTRY["workforce"], "analyze", orig_analyze)
        dispose()


# ---------------------------------------------------------------------------
# 2. Atomic Notification Deduplication
# ---------------------------------------------------------------------------

def test_notification_dedup_same_window_and_preserves_timestamps(tmp_path):
    IsoSession, _, dispose = _make_isolated_session_factory(tmp_path)
    uid = _ensure_user(IsoSession, "dedup1@test.com")
    fixed_time = datetime(2026, 12, 20, 12, 5, 0, tzinfo=timezone.utc)
    dk = build_dedup_key(uid, "inventory.stockout_risk", outlet_id=None, window_seconds=3600, at=fixed_time)

    db = IsoSession()
    try:
        n1, created1 = create_notification_idempotent(
            db, user_id=uid, title="First", message="m1", severity="critical", dedup_key=dk,
        )
        assert created1 is True and n1 is not None
        ack_ts = datetime(2026, 12, 20, 12, 10, 0, tzinfo=timezone.utc)
        res_ts = datetime(2026, 12, 20, 12, 15, 0, tzinfo=timezone.utc)
        n1.status = "resolved"
        n1.is_read = True
        n1.acknowledged_at = ack_ts
        n1.resolved_at = res_ts
        db.commit()

        # Repeating same dedup_key must NOT insert a duplicate or reset timestamps
        n2, created2 = create_notification_idempotent(
            db, user_id=uid, title="Duplicate", message="m2", severity="high", dedup_key=dk,
        )
        db.commit()
        assert created2 is False and n2 is None

        rows = db.query(Notification).filter(Notification.user_id == uid, Notification.dedup_key == dk).all()
        assert len(rows) == 1
        assert rows[0].status == "resolved"
        assert rows[0].acknowledged_at is not None
        assert rows[0].resolved_at is not None
        assert rows[0].title == "First"
    finally:
        db.close()
        dispose()


def test_notification_dedup_outlet_isolation_and_future_window(tmp_path):
    IsoSession, _, dispose = _make_isolated_session_factory(tmp_path)
    uid = _ensure_user(IsoSession, "dedup2@test.com")
    t0 = datetime(2026, 12, 20, 12, 15, 0, tzinfo=timezone.utc)
    t_next = t0 + timedelta(seconds=3601)

    k_out1_w1 = build_dedup_key(uid, "outlet.performance_risk", outlet_id=101, window_seconds=3600, at=t0)
    k_out2_w1 = build_dedup_key(uid, "outlet.performance_risk", outlet_id=202, window_seconds=3600, at=t0)
    k_out1_w2 = build_dedup_key(uid, "outlet.performance_risk", outlet_id=101, window_seconds=3600, at=t_next)

    assert k_out1_w1 != k_out2_w1
    assert k_out1_w1 != k_out1_w2

    db = IsoSession()
    try:
        _, c1 = create_notification_idempotent(db, user_id=uid, title="O1 W1", dedup_key=k_out1_w1)
        _, c2 = create_notification_idempotent(db, user_id=uid, title="O2 W1", dedup_key=k_out2_w1)
        _, c3 = create_notification_idempotent(db, user_id=uid, title="O1 W2", dedup_key=k_out1_w2)
        db.commit()
        assert (c1, c2, c3) == (True, True, True)
    finally:
        db.close()
        dispose()


def test_notification_dedup_concurrent_insertions(tmp_path):
    IsoSession, _, dispose = _make_isolated_session_factory(tmp_path)
    uid = _ensure_user(IsoSession, "dedup_conc@test.com")
    dk = build_dedup_key(uid, "orchestrator.correlated_risk", outlet_id=None, window_seconds=3600)
    barrier = threading.Barrier(6)
    created_flags = []
    errors = []
    lock = threading.Lock()

    def worker():
        s = IsoSession()
        try:
            barrier.wait(timeout=5)
            _, created = create_notification_idempotent(
                s, user_id=uid, title="Race Notice", severity="critical", dedup_key=dk,
            )
            s.commit()
            with lock:
                created_flags.append(created)
        except Exception as exc:
            s.rollback()
            with lock:
                errors.append(exc)
        finally:
            s.close()

    try:
        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert errors == []
        assert created_flags.count(True) == 1
        assert created_flags.count(False) == 5

        verify_db = IsoSession()
        try:
            rows = verify_db.query(Notification).filter(Notification.user_id == uid, Notification.dedup_key == dk).all()
            assert len(rows) == 1
        finally:
            verify_db.close()
    finally:
        dispose()


# ---------------------------------------------------------------------------
# 3. Multi-Worker WebSocket Broker & Optional Redis Pub/Sub
# ---------------------------------------------------------------------------

class _FakeRedisBus:
    """Thread-safe in-memory pub/sub bus simulating Redis Pub/Sub wire delivery."""

    def __init__(self):
        self._lock = threading.Lock()
        self._queues = []

    def from_url(self, url, decode_responses=True, socket_timeout=5):
        return _FakeRedisClient(self)


class _FakeRedisPubSub:
    def __init__(self, bus: _FakeRedisBus):
        self._bus = bus
        self._queue = []
        self._lock = threading.Lock()
        self._closed = False

    def subscribe(self, channel):
        with self._bus._lock:
            self._bus._queues.append((channel, self))

    def push(self, data: str):
        with self._lock:
            if not self._closed:
                self._queue.append(data)

    def get_message(self, timeout=1.0):
        deadline = time.monotonic() + min(timeout, 0.05)
        while time.monotonic() < deadline:
            with self._lock:
                if self._queue:
                    return {"type": "message", "data": self._queue.pop(0)}
            time.sleep(0.01)
        return None

    def close(self):
        self._closed = True


class _FakeRedisClient:
    def __init__(self, bus: _FakeRedisBus):
        self._bus = bus

    def ping(self):
        return True

    def pubsub(self, ignore_subscribe_messages=True):
        return _FakeRedisPubSub(self._bus)

    def publish(self, channel, data: str):
        with self._bus._lock:
            targets = [ps for ch, ps in self._bus._queues if ch == channel]
        for ps in targets:
            ps.push(data)

    def close(self):
        pass


def _drain_loop(loop: asyncio.AbstractEventLoop):
    loop.run_until_complete(asyncio.sleep(0))


def test_broker_memory_mode_status_and_event_id_dedup():
    b = RealtimeBroker(mode="memory")
    st = b.status()
    assert st["mode"] == "memory"
    assert st["redis_connected"] is False
    assert st["degraded"] is False

    loop = asyncio.new_event_loop()
    try:
        sub = b.register(user_id=1, role="admin", allowed_outlet_ids=None, loop=loop)
        b.publish("sale.recorded", {"n": 1}, event_id="evt-fixed-1")
        b.publish("sale.recorded", {"n": 1}, event_id="evt-fixed-1")
        _drain_loop(loop)
        assert sub.queue.qsize() == 1
        b.unregister(sub.client_id)
    finally:
        loop.close()


def test_cross_worker_redis_pubsub_broker_delivery_and_no_duplicates():
    bus = _FakeRedisBus()
    t_a = RedisPubSubTransport("redis://fake:6379/0", "test:chan", redis_module=bus, backoff_initial=0.05)
    t_b = RedisPubSubTransport("redis://fake:6379/0", "test:chan", redis_module=bus, backoff_initial=0.05)
    worker_a = RealtimeBroker(mode="redis", transport=t_a)
    worker_b = RealtimeBroker(mode="redis", transport=t_b)
    worker_a.start()
    worker_b.start()

    loop_a = asyncio.new_event_loop()
    loop_b = asyncio.new_event_loop()
    try:
        deadline = time.monotonic() + 2.0
        while (not t_a.connected or not t_b.connected) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert worker_a.status()["redis_connected"] is True
        assert worker_b.status()["degraded"] is False

        sub_a = worker_a.register(user_id=1, role="admin", allowed_outlet_ids=None, loop=loop_a)
        sub_b_ok = worker_b.register(user_id=2, role="regional_manager", allowed_outlet_ids=[10], loop=loop_b)
        sub_b_blocked = worker_b.register(user_id=3, role="regional_manager", allowed_outlet_ids=[20], loop=loop_b)

        # Publish on worker_a for outlet 10
        worker_a.publish("inventory.low_stock", {"qty": 1}, outlet_id=10, source="inventory")
        # Private event on worker_a for user 2
        worker_a.publish("notification.created", {"title": "Secret"}, outlet_id=10, target_user_id=2)

        time.sleep(0.15)
        _drain_loop(loop_a)
        _drain_loop(loop_b)
        # worker_a local admin got ONLY outlet 10 event once (self-echo ignored; target_user_id=2 skipped)
        assert sub_a.queue.qsize() == 1
        # worker_b authorized RM got BOTH across the Redis bus
        assert sub_b_ok.queue.qsize() == 2
        # worker_b unauthorized RM (outlet 20) got NONE
        assert sub_b_blocked.queue.qsize() == 0
    finally:
        worker_a.stop()
        worker_b.stop()
        loop_a.close()
        loop_b.close()


def test_redis_transport_unavailable_degrades_gracefully():
    class _FailingRedis:
        def from_url(self, *args, **kwargs):
            raise ConnectionError("redis down")

    t = RedisPubSubTransport("redis://dead:6379/0", "test:chan", redis_module=_FailingRedis(), backoff_initial=0.2)
    b = RealtimeBroker(mode="redis", transport=t)
    b.start()
    loop = asyncio.new_event_loop()
    try:
        time.sleep(0.1)
        st = b.status()
        assert st["mode"] == "redis"
        assert st["redis_connected"] is False
        assert st["degraded"] is True
        assert "degraded" in st["note"].lower()

        # Local WebSocket delivery still functions while degraded
        sub = b.register(user_id=1, role="admin", allowed_outlet_ids=None, loop=loop)
        b.publish("sale.recorded", {"amount": 42})
        _drain_loop(loop)
        assert sub.queue.qsize() == 1
        b.unregister(sub.client_id)
    finally:
        b.stop()
        loop.close()


def test_realtime_status_endpoint_reports_broker_mode(client, auth_headers):
    r = client.get("/api/v1/agents/realtime/status", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] in ("memory", "redis")
    assert "worker_id" in body
    assert "redis_connected" in body
    assert "degraded" in body
    assert "note" in body
    assert "active_connections" in body
    assert isinstance(body["recent_events"], list)
