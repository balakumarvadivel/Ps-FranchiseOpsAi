"""
Real Multi-Process Redis 7+ Pub/Sub Verification Harness
--------------------------------------------------------
Skipped automatically when `REDIS_URL` is not set (so local single-worker
pytest runs stay green and never claim fake Redis verification).

When `REDIS_URL` is provided (e.g. in CI with a `redis:7` service container):
1. Starts two INDEPENDENT Uvicorn backend processes (separate PIDs & ports)
   connected to the same Redis server with `REALTIME_BROKER_MODE=redis`.
2. Connects authenticated WebSocket clients to Worker A and Worker B.
3. Dispatches an event on Worker A and asserts Worker B delivers it live
   (cross-process fan-out) AND Worker A delivers it EXACTLY ONCE
   (origin-worker suppression + event_id deduplication).
4. Verifies outlet isolation across workers (South RM never receives North).
5. Verifies `/ready` reports `realtime.redis_connected == true`.
6. Cleanly terminates both worker processes.
"""
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

REDIS_URL = os.environ.get("REDIS_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not REDIS_URL,
    reason="REDIS_URL not set — real Redis 7+ multi-process test requires an isolated Redis server.",
)


def _wait_ready(base_url: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{base_url}/ready", timeout=2.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        time.sleep(0.3)
    raise RuntimeError(f"Worker {base_url} did not become ready within {timeout}s")


def test_real_redis_two_process_fanout_and_isolation():
    import websockets

    db_url = os.environ["DATABASE_URL"]
    backend_dir = str(Path(__file__).resolve().parent.parent)
    base_env = {
        **os.environ,
        "DATABASE_URL": db_url,
        "REALTIME_BROKER_MODE": "redis",
        "REDIS_URL": REDIS_URL,
        "SCHEDULER_ENABLED": "false",
        "RATE_LIMIT_ENABLED": "false",
        "SECRET_KEY": os.environ.get("SECRET_KEY", "ci-redis-test-secret-key-at-least-32-chars"),
        "ENV": "development",
    }

    p_a = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8021", "--log-level", "warning"],
        cwd=backend_dir, env=base_env,
    )
    p_b = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8022", "--log-level", "warning"],
        cwd=backend_dir, env=base_env,
    )
    try:
        assert p_a.pid != p_b.pid
        ready_a = _wait_ready("http://127.0.0.1:8021")
        ready_b = _wait_ready("http://127.0.0.1:8022")
        assert ready_a["realtime"]["redis_connected"] is True
        assert ready_b["realtime"]["redis_connected"] is True

        ts = int(time.time())
        pw = "RedisTestPass123!"
        reg = httpx.post(
            "http://127.0.0.1:8021/api/v1/auth/register",
            json={"full_name": "Redis Admin", "email": f"ra_{ts}@test.com", "password": pw, "role": "admin"},
            timeout=10,
        )
        assert reg.status_code == 201, reg.text
        admin_tok = reg.json()["access_token"]
        hdr = {"Authorization": f"Bearer {admin_tok}"}

        north = httpx.post(
            "http://127.0.0.1:8021/api/v1/outlets", headers=hdr,
            json={"name": "RN", "code": f"RN-{ts}", "city": "D", "state": "DL", "region": "North"},
            timeout=10,
        ).json()
        south = httpx.post(
            "http://127.0.0.1:8021/api/v1/outlets", headers=hdr,
            json={"name": "RS", "code": f"RS-{ts}", "city": "C", "state": "TN", "region": "South"},
            timeout=10,
        ).json()
        rm_tok = httpx.post(
            "http://127.0.0.1:8021/api/v1/auth/register",
            json={"full_name": "Redis RM", "email": f"rrm_{ts}@test.com", "password": pw, "role": "regional_manager", "region": "South"},
            timeout=10,
        ).json()["access_token"]

        async def _verify_ws():
            async with websockets.connect(f"ws://127.0.0.1:8021/api/v1/ws/live?token={admin_tok}") as ws_a, \
                       websockets.connect(f"ws://127.0.0.1:8022/api/v1/ws/live?token={admin_tok}") as ws_b, \
                       websockets.connect(f"ws://127.0.0.1:8022/api/v1/ws/live?token={rm_tok}") as ws_rm_b:
                # Consume initial system.connected frames
                await asyncio.wait_for(ws_a.recv(), timeout=5)
                await asyncio.wait_for(ws_b.recv(), timeout=5)
                await asyncio.wait_for(ws_rm_b.recv(), timeout=5)

                async def _drain(ws, idle_timeout: float = 0.8, max_frames: int = 50) -> list[dict]:
                    frames: list[dict] = []
                    for _ in range(max_frames):
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=idle_timeout)
                        except asyncio.TimeoutError:
                            break
                        frames.append(json.loads(raw))
                    return frames

                # Publish NORTH event on Worker A (triggers sale.recorded + legitimate agent lifecycle frames)
                d_n = httpx.post(
                    "http://127.0.0.1:8021/api/v1/agents/events/dispatch", headers=hdr,
                    json={"event_type": "sale.recorded", "outlet_id": north["id"], "severity": "low", "payload": {"marker": "redis_north"}},
                    timeout=10,
                )
                assert d_n.status_code < 400, d_n.text
                north_event_id = d_n.json()["event_id"]

                # Collect ALL frames delivered on Worker A, Worker B, and South RM B
                frames_a, frames_b, frames_rm_n = await asyncio.gather(
                    _drain(ws_a),
                    _drain(ws_b),
                    _drain(ws_rm_b),
                )

                # Both Admin A (local) and Admin B (via Redis) receive the exact dispatched event_id EXACTLY ONCE
                a_matches = [m for m in frames_a if m.get("event_id") == north_event_id]
                b_matches = [m for m in frames_b if m.get("event_id") == north_event_id]
                assert len(a_matches) == 1, f"Expected 1 delivery of {north_event_id} on Worker A, got {len(a_matches)}"
                assert len(b_matches) == 1, f"Expected 1 delivery of {north_event_id} on Worker B, got {len(b_matches)}"
                assert a_matches[0]["event_id"] == b_matches[0]["event_id"]
                assert a_matches[0]["outlet_id"] == north["id"]
                assert b_matches[0]["outlet_id"] == north["id"]

                # ZERO duplicate event_ids of ANY type on Worker A or Worker B (catches any Redis echo!)
                a_ids = [m["event_id"] for m in frames_a if m.get("event_id")]
                b_ids = [m["event_id"] for m in frames_b if m.get("event_id")]
                assert len(a_ids) == len(set(a_ids)), f"Duplicate event_ids on Worker A: {a_ids}"
                assert len(b_ids) == len(set(b_ids)), f"Duplicate event_ids on Worker B: {b_ids}"

                # South RM on Worker B must NEVER receive North outlet events
                assert not any(m.get("outlet_id") == north["id"] for m in frames_rm_n), (
                    f"South RM leaked North event: {frames_rm_n}"
                )

                # Publish SOUTH event on Worker B -> Admin A (via Redis) AND South RM B MUST receive it EXACTLY ONCE
                d_s = httpx.post(
                    "http://127.0.0.1:8022/api/v1/agents/events/dispatch", headers=hdr,
                    json={"event_type": "sale.recorded", "outlet_id": south["id"], "severity": "low", "payload": {"marker": "redis_south"}},
                    timeout=10,
                )
                assert d_s.status_code < 400, d_s.text
                south_event_id = d_s.json()["event_id"]

                frames_a2, frames_rm_s = await asyncio.gather(
                    _drain(ws_a),
                    _drain(ws_rm_b),
                )
                a2_matches = [m for m in frames_a2 if m.get("event_id") == south_event_id]
                rm_matches = [m for m in frames_rm_s if m.get("event_id") == south_event_id]
                assert len(a2_matches) == 1, f"Worker A missed or duplicated South event {south_event_id}"
                assert len(rm_matches) == 1, f"South RM missed or duplicated South event {south_event_id}"
                assert rm_matches[0]["outlet_id"] == south["id"]

        asyncio.run(_verify_ws())
    finally:
        for proc in (p_a, p_b):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
