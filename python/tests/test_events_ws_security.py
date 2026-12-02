import asyncio
import types
from time import monotonic

import stitch_backend.api.events_ws as events_ws
from stitch_backend.api.events_ws import websocket_authorized, websocket_origin_allowed


def test_websocket_origin_validation():
    allowed = {"http://localhost:25584", "http://127.0.0.1:25584"}
    assert websocket_origin_allowed(None, allowed) is True
    assert websocket_origin_allowed("http://localhost:25584", allowed) is True
    assert websocket_origin_allowed("https://evil.example", allowed) is False


async def test_websocket_auth_rejects_missing_session_when_web_auth_enabled(monkeypatch):
    import stitch_backend.config as config

    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: types.SimpleNamespace(auth_enabled=True, desktop_mode=False),
    )
    ws = types.SimpleNamespace(cookies={}, headers={})
    assert await websocket_authorized(ws) is False


async def test_websocket_auth_desktop_mode_keeps_loopback_machine_owner_trust(monkeypatch):
    import stitch_backend.config as config

    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: types.SimpleNamespace(auth_enabled=True, desktop_mode=True),
    )
    ws = types.SimpleNamespace(cookies={}, headers={}, client=("127.0.0.1", 4444))
    assert await websocket_authorized(ws) is True


async def test_websocket_auth_desktop_mode_rejects_direct_remote_guest(monkeypatch):
    import stitch_backend.config as config

    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: types.SimpleNamespace(auth_enabled=True, desktop_mode=True),
    )
    ws = types.SimpleNamespace(cookies={}, headers={}, client=("203.0.113.7", 4444))
    assert await websocket_authorized(ws) is False


async def test_websocket_auth_desktop_mode_rejects_untrusted_forwarded_client(monkeypatch):
    import stitch_backend.config as config

    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: types.SimpleNamespace(auth_enabled=True, desktop_mode=True),
    )
    ws = types.SimpleNamespace(
        cookies={},
        headers={"x-forwarded-for": "127.0.0.1"},
        client=("127.0.0.1", 4444),
    )
    assert await websocket_authorized(ws) is False


async def test_websocket_auth_disabled_is_loopback_only(monkeypatch):
    import stitch_backend.config as config

    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: types.SimpleNamespace(auth_enabled=False, desktop_mode=True),
    )
    local = types.SimpleNamespace(cookies={}, headers={}, client=("127.0.0.1", 4444))
    remote = types.SimpleNamespace(cookies={}, headers={}, client=("203.0.113.7", 4444))
    assert await websocket_authorized(local) is True
    assert await websocket_authorized(remote) is False


async def test_websocket_auth_desktop_mode_uses_trusted_proxy_xff(monkeypatch):
    import stitch_backend.config as config

    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: types.SimpleNamespace(
            auth_enabled=True,
            desktop_mode=True,
            trusted_proxy_cidrs="127.0.0.1/32,::1/128",
        ),
    )
    local = types.SimpleNamespace(
        cookies={},
        headers={"x-forwarded-for": "127.0.0.1"},
        client=("127.0.0.1", 4444),
    )
    remote = types.SimpleNamespace(
        cookies={},
        headers={"x-forwarded-for": "203.0.113.7"},
        client=("127.0.0.1", 4444),
    )
    assert await websocket_authorized(local) is True
    assert await websocket_authorized(remote) is False


class _FakeWebSocket:
    def __init__(self):
        self.headers = {}
        self.cookies = {}
        self.accepted = False
        self.close_code = None

    async def accept(self):
        self.accepted = True

    async def close(self, code: int = 1000):
        self.close_code = code

    async def send_json(self, payload):
        raise AssertionError(f"no event expected: {payload}")


async def test_websocket_periodic_revalidation_closes_invalid_session(monkeypatch):
    """An idle authenticated web connection must not outlive its session."""
    decisions = iter((True, False))

    async def fake_authorized(_ws):
        return next(decisions, False)

    monkeypatch.setattr(events_ws, "websocket_authorized", fake_authorized)
    monkeypatch.setattr(events_ws, "_WS_REVALIDATE_SECONDS", 0.01)
    ws = _FakeWebSocket()

    task = asyncio.create_task(events_ws.events_websocket(ws))
    await asyncio.wait_for(task, timeout=2)

    assert ws.accepted is True
    assert ws.close_code == 4401


class _SendingFakeWebSocket(_FakeWebSocket):
    def __init__(self):
        super().__init__()
        self.sent = []

    async def send_json(self, payload):
        self.sent.append(payload)


async def test_websocket_revalidation_still_happens_on_busy_event_stream(monkeypatch):
    """A constant flow of events must not reset away the revalidation deadline."""
    decisions = iter((True, False))

    async def fake_authorized(_ws):
        return next(decisions, False)

    monkeypatch.setattr(events_ws, "websocket_authorized", fake_authorized)
    monkeypatch.setattr(events_ws, "_WS_REVALIDATE_SECONDS", 0.05)
    ws = _SendingFakeWebSocket()
    registered_queues = []
    real_register = events_ws.event_bus.register_ws_client

    def capture_register(queue):
        registered_queues.append(queue)
        real_register(queue)

    monkeypatch.setattr(events_ws.event_bus, "register_ws_client", capture_register)

    task = asyncio.create_task(events_ws.events_websocket(ws))
    while not registered_queues:
        await asyncio.sleep(0.001)
    queue = registered_queues[0]

    deadline = monotonic() + 0.15
    while not task.done() and monotonic() < deadline:
        if queue.empty():
            queue.put_nowait({"event": "test.busy", "data": {"ok": True}})
        await asyncio.sleep(0.001)
    await asyncio.wait_for(task, timeout=2)

    assert ws.sent, "the busy-stream premise did not deliver events"
    assert ws.close_code == 4401

async def test_websocket_event_filter_hides_other_users_and_operator_telemetry():
    user = types.SimpleNamespace(id=7, role="user")

    assert await events_ws.websocket_event_visible(
        {"event": "security.guard.alert", "data": {"message": "x"}}, user,
    ) is False
    assert await events_ws.websocket_event_visible(
        {"event": "custom", "data": {"ownerId": 8}}, user,
    ) is False
    assert await events_ws.websocket_event_visible(
        {"event": "custom", "data": {"ownerId": 7}}, user,
    ) is True
    assert await events_ws.websocket_event_visible(
        {"event": "app.started", "data": {}}, user,
    ) is True


async def test_websocket_event_filter_admin_and_desktop_keep_broadcast():
    admin = types.SimpleNamespace(id=1, role="admin")
    payload = {"event": "security.guard.alert", "data": {"message": "x"}}
    assert await events_ws.websocket_event_visible(payload, admin) is True
    assert await events_ws.websocket_event_visible(payload, None) is True


async def test_websocket_account_event_uses_object_ownership(monkeypatch):
    user = types.SimpleNamespace(id=7, role="user")
    async def _hidden_account(_account_id, _user_id):
        return False

    monkeypatch.setattr(events_ws, "_account_visible_to_user", _hidden_account)

    assert await events_ws.websocket_event_visible(
        {"event": "accounts.refresh_progress", "data": {"accountId": "acc-1"}}, user,
    ) is False
