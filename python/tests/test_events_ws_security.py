import types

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


async def test_websocket_auth_desktop_mode_keeps_machine_owner_trust(monkeypatch):
    import stitch_backend.config as config

    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: types.SimpleNamespace(auth_enabled=True, desktop_mode=True),
    )
    ws = types.SimpleNamespace(cookies={}, headers={})
    assert await websocket_authorized(ws) is True
