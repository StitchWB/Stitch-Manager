"""Regression: gateway worker silent-death class.

The write pool is size-1; a stuck pass acquisition used to kill the
discovery worker forever, and one failing worker start took down all
gateway supervision.  These tests pin the timeout and isolation behaviour.
"""

from __future__ import annotations

import asyncio

import pytest

from stitch_backend import startup
from stitch_backend.domains.ai_gateway.discovery_worker import DiscoveryWorker


@pytest.fixture
def reset_worker(monkeypatch):
    monkeypatch.setattr(DiscoveryWorker, "_task", None)
    monkeypatch.setattr(DiscoveryWorker, "_last_pass_outcome", "never")
    yield


async def test_discovery_pass_timeout_is_recorded_not_fatal(monkeypatch, reset_worker):
    async def hang():
        await asyncio.sleep(3600)

    monkeypatch.setattr(DiscoveryWorker, "_discover_all", hang)
    monkeypatch.setattr(DiscoveryWorker, "_maybe_prune_stale", hang)
    monkeypatch.setattr(
        "stitch_backend.domains.ai_gateway.discovery_worker.PASS_TIMEOUT_SECONDS", 0.05
    )
    monkeypatch.setattr(DiscoveryWorker, "_interval_seconds", 0.01)

    await DiscoveryWorker.start(interval_seconds=0.01)
    assert DiscoveryWorker._task is not None
    for _ in range(100):
        await asyncio.sleep(0.02)
        if DiscoveryWorker._last_pass_outcome == "timeout":
            break
    assert DiscoveryWorker._last_pass_outcome == "timeout"
    # worker survives the timed-out pass and keeps looping
    assert DiscoveryWorker._task.done() is False
    await DiscoveryWorker.stop()
    assert DiscoveryWorker._task is None


async def test_discovery_ok_pass_records_ok(monkeypatch, reset_worker):
    async def noop():
        return None

    monkeypatch.setattr(DiscoveryWorker, "_discover_all", noop)
    monkeypatch.setattr(DiscoveryWorker, "_maybe_prune_stale", noop)
    await DiscoveryWorker.start(interval_seconds=0.01)
    for _ in range(100):
        await asyncio.sleep(0.02)
        if DiscoveryWorker._last_pass_outcome == "ok":
            break
    assert DiscoveryWorker._last_pass_outcome == "ok"
    await DiscoveryWorker.stop()


async def test_discovery_first_pass_is_immediate(monkeypatch, reset_worker):
    # sleep-first meant every backend restart blinded the catalog for a full
    # interval (3600s); the first pass must run at startup instead.
    ran = asyncio.Event()

    async def noop():
        ran.set()

    monkeypatch.setattr(DiscoveryWorker, "_discover_all", noop)
    monkeypatch.setattr(DiscoveryWorker, "_maybe_prune_stale", noop)
    await DiscoveryWorker.start(interval_seconds=3600)
    assert await asyncio.wait_for(ran.wait(), timeout=2.0)
    await DiscoveryWorker.stop()


async def test_probe_pass_timeout_is_recorded_not_fatal(monkeypatch):
    from stitch_backend.domains.ai_gateway import probe_worker as pw_mod
    from stitch_backend.domains.ai_gateway.probe_worker import ProbeWorker

    monkeypatch.setattr(ProbeWorker, "_task", None)
    monkeypatch.setattr(ProbeWorker, "_last_pass_outcome", "never")
    # ProbeWorker.start() rewrites the module-global cold-start anchor that
    # gates probe-burst budgeting in other tests — pin it so teardown restores
    # the pre-test value regardless of what start() wrote in between.
    monkeypatch.setattr(pw_mod, "_PROBE_WORKER_STARTED_AT", pw_mod._PROBE_WORKER_STARTED_AT)

    async def hang(*args, **kwargs):
        await asyncio.sleep(3600)

    monkeypatch.setattr(ProbeWorker, "_probe_all", hang)
    monkeypatch.setattr(
        "stitch_backend.domains.ai_gateway.probe_worker.PASS_TIMEOUT_SECONDS", 0.05
    )
    await ProbeWorker.start(interval_seconds=0.01)
    for _ in range(100):
        await asyncio.sleep(0.02)
        if ProbeWorker._last_pass_outcome == "timeout":
            break
    assert ProbeWorker._last_pass_outcome == "timeout"
    assert ProbeWorker._task.done() is False
    assert ProbeWorker.status()["lastPassOutcome"] == "timeout"
    await ProbeWorker.stop()
    monkeypatch.setattr(ProbeWorker, "_task", None)
    monkeypatch.setattr(ProbeWorker, "_last_pass_outcome", "never")


async def test_start_gateway_workers_isolates_failures(monkeypatch):
    started: list[str] = []

    class _Ok:
        @classmethod
        async def start(cls, **kw):
            started.append(cls.__name__)

    class _Boom:
        @classmethod
        async def start(cls, **kw):
            raise RuntimeError("boom")

    monkeypatch.setattr(
        "stitch_backend.domains.ai_gateway.discovery_worker.DiscoveryWorker", _Ok
    )
    monkeypatch.setattr(
        "stitch_backend.domains.ai_gateway.probe_worker.ProbeWorker", _Boom
    )
    monkeypatch.setattr(
        "stitch_backend.domains.ai_gateway.velly_bridge.VellyBridgeWorker", _Ok
    )
    monkeypatch.setattr(
        "stitch_backend.domains.ai_gateway.plugin_bridge.PluginBridgeWorker", _Ok
    )

    await startup.start_gateway_workers()
    # boom worker failing must not prevent the others from starting
    assert started.count("_Ok") == 3
