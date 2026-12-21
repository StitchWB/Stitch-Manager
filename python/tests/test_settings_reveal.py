"""Tests for the explicit settings secret-reveal command."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from stitch_backend.core.command_registry import get_command_meta
from stitch_backend.domains.settings.commands import cmd_reveal_setting
from stitch_backend.domains.settings.models import Setting
from stitch_backend.domains.settings.service import PASSWORD_MASK, SettingsService


def test_reveal_setting_has_secret_access_metadata():
    meta = get_command_meta("reveal_setting")
    assert meta.readonly is True
    assert meta.admin_only is True
    assert "secret_access" in meta.risk_categories
    assert meta.approval_class == "once"


@pytest.fixture
async def settings_session(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'settings-reveal.db'}",
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Setting.__table__.create)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


async def _seed_scoped_password(session: AsyncSession) -> None:
    session.add_all(
        [
            Setting(key="imapPassword", value="global-secret", updated_at=""),
            Setting(key="u7:imapPassword", value="user-secret", updated_at=""),
        ]
    )
    await session.commit()


@pytest.mark.asyncio
async def test_get_raw_value_prefers_user_scope_and_does_not_mask(settings_session):
    await _seed_scoped_password(settings_session)
    svc = SettingsService(settings_session)

    assert await svc.get_raw_value("imapPassword", owner_id=7) == "user-secret"
    assert (await svc.get_all(owner_id=7))["imapPassword"] == PASSWORD_MASK


@pytest.mark.asyncio
async def test_get_raw_value_falls_back_to_global_and_isolates_other_users(settings_session):
    await _seed_scoped_password(settings_session)
    svc = SettingsService(settings_session)

    assert await svc.get_raw_value("imapPassword", owner_id=8) == "global-secret"
    assert await svc.get_raw_value("imapPassword", owner_id=None) == "global-secret"

    settings_session.add(Setting(key="u7:gmailAppPassword", value="gmail-secret", updated_at=""))
    await settings_session.commit()
    assert await svc.get_raw_value("gmailAppPassword", owner_id=8) is None


@pytest.mark.asyncio
async def test_reveal_setting_command_returns_plaintext(settings_session, monkeypatch):
    import stitch_backend.domains.settings.commands as settings_commands

    await _seed_scoped_password(settings_session)

    async def fake_read_session(op):
        return await op(settings_session)

    async def fake_permission(_params, _key):
        return None

    monkeypatch.setattr(settings_commands, "run_in_read_session", fake_read_session)
    monkeypatch.setattr(settings_commands, "ensure_permission", fake_permission)

    result = await cmd_reveal_setting(
        {"key": "imapPassword", "_caller_user_id": 7, "_caller_role": "admin"}
    )
    assert result == {"key": "imapPassword", "value": "user-secret"}


@pytest.mark.asyncio
async def test_reveal_setting_rejects_non_admin_when_auth_enabled(monkeypatch):
    import stitch_backend.config as config

    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(auth_enabled=True))

    with pytest.raises(HTTPException) as exc_info:
        await cmd_reveal_setting({"key": "imapPassword", "_caller_role": "user"})

    assert exc_info.value.status_code == 403


@pytest.mark.asyncio
async def test_reveal_setting_rejects_non_password_keys(settings_session, monkeypatch):
    import stitch_backend.domains.settings.commands as settings_commands

    async def fake_read_session(op):
        return await op(settings_session)

    async def fake_permission(_params, _key):
        return None

    monkeypatch.setattr(settings_commands, "run_in_read_session", fake_read_session)
    monkeypatch.setattr(settings_commands, "ensure_permission", fake_permission)

    with pytest.raises(HTTPException) as exc_info:
        await cmd_reveal_setting(
            {"key": "proxyList", "_caller_user_id": 7, "_caller_role": "admin"}
        )

    assert exc_info.value.status_code == 400
    assert "password-class" in exc_info.value.detail
