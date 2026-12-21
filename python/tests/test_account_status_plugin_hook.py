"""Provider-plugin dispatch tests for account status checks."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from stitch_backend.core import command_registry
from stitch_backend.domains.account_status import service


async def _make_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.execute(text("""
            CREATE TABLE accounts (
                id TEXT PRIMARY KEY,
                provider TEXT,
                email TEXT,
                password TEXT,
                token TEXT,
                refresh_token TEXT,
                api_key TEXT,
                expires_at TEXT,
                status TEXT,
                quota_used INTEGER,
                quota_limit INTEGER,
                quota_checked_at TEXT,
                last_checked_at TEXT,
                updated_at TEXT,
                cooldown_until TEXT
            )
        """))
        await conn.execute(text("""
            INSERT INTO accounts (
                id, provider, email, token, expires_at, status,
                quota_used, quota_limit
            ) VALUES (
                'acct-1', 'plugtest', 'p@example.com', 'plain-token', NULL,
                'active', 0, 0
            )
        """))
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@pytest.mark.asyncio
async def test_provider_plugin_hook_runs_before_legacy_expiry_gate(monkeypatch) -> None:
    engine, session_factory = await _make_session()
    seen: dict[str, object] = {}

    class PluginProvider:
        @staticmethod
        async def check_account_status(account: dict) -> dict:
            seen["token"] = account.get("token")
            return {
                "is_active": False,
                "plan": "free",
                "quota_used": 100,
                "quota_limit": 100,
                "account_status": "limit_hit",
                "resets_at": 1_800_000_000,
                "cooldown_until": 1_800_000_000,
                "raw": '{"usage":"full"}',
            }

    monkeypatch.setattr(
        command_registry, "scan_providers", lambda: {"plugtest": PluginProvider}
    )

    async with session_factory() as session:
        result = await service.check_account_status(session, "acct-1")
        row = (
            await session.execute(
                text("SELECT status, quota_used, quota_limit, cooldown_until FROM accounts")
            )
        ).one()

    await engine.dispose()
    assert seen["token"] == "plain-token"
    assert result["isActive"] is False
    assert result["quotaUsed"] == 100
    assert result["quotaLimit"] == 100
    assert result["resetsAt"].startswith("2027-01-15")
    assert result["cooldownUntil"].startswith("2027-01-15")
    assert row.status == "limit_hit"
    assert row.quota_used == 100
    assert row.quota_limit == 100
    assert row.cooldown_until.startswith("2027-01-15")


@pytest.mark.asyncio
async def test_provider_plugin_transient_error_is_not_persisted(monkeypatch) -> None:
    engine, session_factory = await _make_session()

    class PluginProvider:
        @staticmethod
        def check_account_status(account: dict) -> dict:
            return {
                "is_active": False,
                "plan": "Error",
                "error": "network timeout",
                "persist": False,
            }

    monkeypatch.setattr(
        command_registry, "scan_providers", lambda: {"plugtest": PluginProvider}
    )

    async with session_factory() as session:
        result = await service.check_account_status(session, "acct-1")
        row = (
            await session.execute(text("SELECT status, quota_used, quota_limit FROM accounts"))
        ).one()

    await engine.dispose()
    assert result["plan"] == "Error"
    assert result["rawResponse"] == "network timeout"
    assert row.status == "active"
    assert row.quota_used == 0
    assert row.quota_limit == 0


@pytest.mark.asyncio
async def test_provider_without_hook_uses_legacy_expiry_gate(monkeypatch) -> None:
    engine, session_factory = await _make_session()
    monkeypatch.setattr(command_registry, "scan_providers", lambda: {})

    async with session_factory() as session:
        result = await service.check_account_status(session, "acct-1")

    await engine.dispose()
    assert result["isActive"] is False
    assert result["plan"] == "Expired"


@pytest.mark.asyncio
async def test_provider_plugin_receives_account_egress_proxy(monkeypatch) -> None:
    engine, session_factory = await _make_session()
    seen: dict[str, object] = {}
    proxy_url = "http://user:pass@proxy.example.com:8080"

    class PluginProvider:
        @staticmethod
        async def check_account_status(account: dict) -> dict:
            seen["proxy"] = account.get("_egress_proxy_url")
            return {"is_active": True, "plan": "free"}

    async def fake_resolve(session, account):
        return proxy_url

    monkeypatch.setattr(
        command_registry, "scan_providers", lambda: {"plugtest": PluginProvider}
    )
    monkeypatch.setattr(
        "stitch_backend.domains.proxy_library.account_egress.resolve_account_proxy_url",
        fake_resolve,
    )

    async with session_factory() as session:
        result = await service.check_account_status(session, "acct-1")

    await engine.dispose()
    assert result["isActive"] is True
    assert seen["proxy"] == proxy_url
