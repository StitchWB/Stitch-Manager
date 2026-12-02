"""Application settings loaded from .env / environment variables."""

from __future__ import annotations

import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from stitch_backend.core.security_posture import (
    DEPLOYMENT_PROFILE_DESKTOP_PROTECTED,
    DEPLOYMENT_PROFILE_VDS,
    normalize_deployment_profile,
)

# ── Project root detection ────────────────────────────────────────────────────
# In dev mode: python/stitch_backend/config.py  →  parent.parent = repo root
# In PyInstaller .exe: use sys._MEIPASS (bundled resources directory)

if getattr(sys, 'frozen', False):
    # Running as PyInstaller bundle
    REPO_ROOT = Path(cast('Any', sys)._MEIPASS)
else:
    # Running from source
    _BACKEND_DIR = Path(__file__).resolve().parent          # python/stitch_backend
    PYTHON_DIR = _BACKEND_DIR.parent                        # python/
    REPO_ROOT = PYTHON_DIR.parent                           # repo root

# Some launchers (elevated desktop app, services) start the backend without
# LOCALAPPDATA in the environment.  Third-party caches that derive their
# directory from it (shardx SDK → %LOCALAPPDATA%\shardx-sdk) would otherwise
# silently use a different location per process: the status probe says
# "not installed" while another process already downloaded the engine, and
# launches re-download 170 MB into a second directory.  Normalize once, here,
# so the backend AND every worker it spawns agree on the canonical cache.
if sys.platform == "win32":
    os.environ.setdefault("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))


def _app_data_dir() -> Path:
    """Return the OS-specific local app-data directory (mirrors Rust ``dirs::data_local_dir``).

    - Windows: ``%LOCALAPPDATA%``  (``C:\\Users\\<user>\\AppData\\Local``)
    - macOS:   ``~/Library/Application Support``
    - Linux:   ``~/.local/share``
    """
    if sys.platform == "win32":
        import os
        local = os.environ.get("LOCALAPPDATA")
        if local:
            return Path(local)
        return Path.home() / "AppData" / "Local"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    # Linux / other
    return Path.home() / ".local" / "share"


def _default_db_url() -> str:
    """Build the default SQLite URL pointing at the same DB the Rust backend uses.

    Path: ``{data_local_dir}/stitch-manager/stitch.db``
    Falls back to ``REPO_ROOT/stitch.db`` when the canonical dir doesn't exist
    (e.g. fresh dev checkout without an installed backend app).
    """
    canonical = _app_data_dir() / "stitch-manager"
    if canonical.is_dir():
        db_path = canonical / "stitch.db"
    else:
        # Dev fallback — use repo root so tests / first-run still work
        db_path = REPO_ROOT / "stitch.db"
        canonical.mkdir(parents=True, exist_ok=True)
    return f"sqlite+aiosqlite:///{db_path}"


class Settings(BaseSettings):
    """All tunables for the Stitch backend.  Values come from .env first,
    then OS env vars, then the defaults declared here."""

    model_config = SettingsConfigDict(
        env_file=str(REPO_ROOT / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Server / deployment profile ───────────────────────────────────────────
    host: str = "127.0.0.1"
    port: int = 25584
    debug: bool = False
    log_level: str = "INFO"
    # Machine-checkable deployment contract.  ``desktop`` preserves the local
    # convenience model; ``desktop-protected`` opts a desktop install into
    # mandatory auth and stronger operator expectations; ``vds`` is the
    # network/multi-user contract.  Reads ``STITCH_DEPLOYMENT_PROFILE``.
    deployment_profile: str = Field(
        "desktop",
        validation_alias=AliasChoices("deployment_profile", "STITCH_DEPLOYMENT_PROFILE"),
    )

    # ── LiteLLM gateway ────────────────────────────────────────────────────────
    litellm_gateway_enabled: bool = True
    litellm_gateway_local_api_key: str | None = None
    litellm_gateway_model_prefix: str = "/v1"
    # Cross-model chain tried when the requested public model has no live route.
    ai_gateway_fallback_enabled: bool = False
    ai_gateway_fallback_models: str = ""

    # ── CORS ──────────────────────────────────────────────────────────────────
    # Restricted to known dev origins. "*" with allow_credentials=True lets any
    # webpage call this local API (no auth layer yet). Set STITCH_CORS_ORIGINS
    # (comma-separated) in .env to widen for production / other dev ports.
    # WebView2 uses http://localhost:25584 as origin when loading from the backend.
    cors_origins: str = Field(
        default="http://localhost:5173,http://localhost:5174,http://localhost:3000,"
        "http://localhost:25584,http://127.0.0.1:25584",
        validation_alias=AliasChoices("cors_origins", "STITCH_CORS_ORIGINS"),
    )

    # ── Database ──────────────────────────────────────────────────────────────
    database_url: str = ""  # computed dynamically if empty
    db_echo: bool = False            # SQLAlchemy statement logging
    # Write-engine pool size (SQLite single-writer serializes writes; >1 only
    # helps when multiple worker processes share the DB).  When >1, busy_timeout
    # is scaled accordingly to handle the increased contention.
    db_write_pool_size: int = Field(
        1,
        validation_alias=AliasChoices("db_write_pool_size", "STITCH_DB_WRITE_POOL_SIZE"),
    )

    @model_validator(mode="after")
    def _compute_db_url(self) -> Settings:
        """Fill in database_url with the canonical path when not set via env."""
        if not self.database_url:
            self.database_url = _default_db_url()
        return self

    # ── Native AI gateway ───────────────────────────────────────────────────
    proxy_port: int = 20128

    # ── AiApiRadar proxy ─────────────────────────────────────────────────────
    # Base URL for the AiApiRadar community API (offers + stats).  Overridable
    # via the AIRADAR_API_URL env var.
    airadadar_api_url: str = "https://aiapiradar.whitebite.ru"
    # Admin token for AiApiRadar's admin-gated endpoints (found keys).
    airadar_admin_token: str = ""
    # Base URL for the found-keys endpoints; the secret endpoint lives on the
    # VDS instance only (vds-only on the radar side). Falls back to
    # airadadar_api_url when empty.
    airadar_keys_url: str = ""
    # Shared secret with AiApiRadar (same value as AIRADAR_STITCH_SECRET there):
    # mint short-lived HS256 role assertions so Stitch-authenticated VIP+ users
    # read found keys without a second login. Empty → AIRADAR_ADMIN_TOKEN.
    radar_shared_secret: str = ""
    # Minimum role allowed to read found keys
    # (ladder: user < vip < premium < elite < admin).
    radar_min_role: str = "vip"

    # ── Email / IMAP ──────────────────────────────────────────────────────────
    imap_host: str | None = None
    imap_port: int = 993
    imap_user: str | None = None
    imap_password: str | None = None
    imap_folder: str = "INBOX"

    # ── Captcha solving ───────────────────────────────────────────────────────
    captcha_provider: str = "turnstile"   # turnstile | hcaptcha
    captcha_api_key: str | None = None

    # ── Registration ──────────────────────────────────────────────────────────
    reg_max_concurrency: int = 3
    reg_default_retries: int = 3

    # ── App-level auth (VDS / multi-user mode) ────────────────────────────────
    # On by default — the auth subsystem (login/setup/me/users) is always
    # wired up.  Disable via ``STITCH_AUTH_ENABLED=0`` for headless / dev
    # runs (the middleware becomes a no-op and the auth endpoints return
    # synthetic responses).  The env var name uses the ``STITCH_`` prefix
    # (accepted via ``AliasChoices``); the bare ``AUTH_ENABLED`` name is
    # also accepted for backwards compatibility.
    auth_enabled: bool = Field(
        True,
        validation_alias=AliasChoices("auth_enabled", "STITCH_AUTH_ENABLED"),
    )
    # Force login to be mandatory from first run (VDS / multi-user
    # deployments).  When ``False`` (desktop default), the app is usable
    # without login until the first user is created via ``/api/auth/setup``
    # — after which ``has_users > 0`` makes login mandatory.  Effective
    # ``required = auth_required OR (has_users > 0)``.  VDS sets
    # ``STITCH_AUTH_REQUIRED=1`` to enforce auth from the first run.
    auth_required: bool = Field(
        False,
        validation_alias=AliasChoices("auth_required", "STITCH_AUTH_REQUIRED"),
    )
    # Desktop mode marker (set by the desktop launcher / dev launcher).  A
    # guest session on a desktop backend is the machine owner → admin caller
    # context, but only when the network transport itself is genuinely local
    # (see stitch_backend.core.net_boundary).  Never set on the VDS (web guests
    # must stay below every tier).
    desktop_mode: bool = Field(
        False,
        validation_alias=AliasChoices("desktop_mode", "STITCH_DESKTOP_MODE"),
    )
    # Comma-separated CIDRs of reverse proxies whose forwarding headers may be
    # trusted (for example ``127.0.0.1/32,::1/128`` for a correctly configured
    # local proxy, or the LAN IP of an upstream proxy).  Empty is intentionally
    # fail-closed: client-supplied XFF is ignored for identity/throttle trust.
    # A trusted proxy must overwrite XFF or append the immediate client IP;
    # passing a client-supplied chain through unchanged remains spoofable.
    trusted_proxy_cidrs: str = Field(
        "",
        validation_alias=AliasChoices(
            "trusted_proxy_cidrs", "STITCH_TRUSTED_PROXY_CIDRS", "TRUSTED_PROXY_CIDRS"
        ),
    )
    # Domain-binding gate (desktop).  When ``True``, the desktop (auth
    # disabled, no caller context) no longer gets the ``{"*"}`` wildcard:
    # official plugins are only entitled per the server-granted activation
    # entitlements (``.activation``); an unactivated desktop gets nothing
    # official.  Community plugins stay open regardless.  Default ``False``
    # preserves the legacy "everything works without activation" behavior so
    # this can be rolled out in phases (flip on once activation UX ships).
    require_activation: bool = Field(
        False,
        validation_alias=AliasChoices(
            "require_activation", "STITCH_REQUIRE_ACTIVATION"
        ),
    )
    # Bootstrap only — used by the lifespan / ``create-admin`` CLI to seed the
    # first admin account.  Never logged.  Reads ``STITCH_ADMIN_PASSWORD``.
    admin_password: str | None = Field(
        None,
        validation_alias=AliasChoices("admin_password", "STITCH_ADMIN_PASSWORD"),
    )
    # Bootstrap only — used by the lifespan to seed the dedicated security
    # operator approval password hash when none is configured yet.  Never
    # logged.  Reads ``STITCH_OPERATOR_PASSWORD`` (the same variable the
    # ``create-admin`` CLI accepts as operator proof).  Once seeded, the
    # dedicated password is the only accepted operator approval proof
    # (capability split) — set this only when that separation is intended.
    operator_password: str | None = Field(
        None,
        validation_alias=AliasChoices("operator_password", "STITCH_OPERATOR_PASSWORD"),
    )
    # Out-of-band bootstrap token for the unauthenticated first-admin setup
    # endpoint.  ``POST /api/auth/setup`` is loopback-only by default; a
    # network-reachable instance (VDS) either uses the ``create-admin`` CLI
    # over SSH, or configures this token out-of-band and provides it as the
    # ``setupToken`` body field / ``X-Setup-Token`` header.  Empty means no
    # remote setup is possible at all (fail-closed).  Never logged.
    setup_token: str = Field(
        "",
        validation_alias=AliasChoices("setup_token", "STITCH_SETUP_TOKEN"),
    )
    # Shared admin secret (X-Admin-Key) used by the Telegram bot to manage web
    # accounts (set password / sync username). Same value as the distribution
    # server's STITCH_SERVER_ADMIN_KEY on the VDS. Never logged.
    admin_key: str = Field(
        "",
        validation_alias=AliasChoices("admin_key", "STITCH_ADMIN_KEY"),
    )

    # ── Telegram OIDC login ────────────────────────────────────────────────────
    # ``legacy`` (default) keeps the one-time bot-code flow
    # (``POST /api/auth/login_telegram``); ``oidc`` switches to verifying
    # Telegram-issued OIDC ``id_token``s (RS256 via JWKS).
    # The BotOwner flips this irreversibly after both products ship OIDC support.
    # Invalid values fail fast at startup (model_validator below).
    tg_auth_mode: str = Field(
        "legacy",
        validation_alias=AliasChoices("tg_auth_mode", "TG_AUTH_MODE"),
    )
    # The Telegram bot's numeric id — used as the JWT ``aud`` claim.  Defaults to
    # @whitebite_stitch_bot's id.  Override via ``TG_BOT_CLIENT_ID`` when testing
    # against a different bot.
    tg_bot_client_id: str = Field(
        "8606505679",
        validation_alias=AliasChoices("tg_bot_client_id", "TG_BOT_CLIENT_ID"),
    )

    @model_validator(mode="after")
    def _apply_deployment_profile(self) -> Settings:
        """Normalize the profile, apply secure defaults, and reject contradictions.

        Unset auth/desktop fields are brought up to the profile's security
        floor.  An explicitly configured weaker value is an operator-visible
        misconfiguration rather than input we silently ignore: it fails fast
        here and through the startup invariant check.  The plain ``desktop``
        profile intentionally changes nothing so existing desktop/dev behavior
        is preserved and reported as residual risk.
        """
        profile = normalize_deployment_profile(self.deployment_profile)
        explicit_fields = set(self.model_fields_set)
        self.deployment_profile = profile

        required_floor: dict[str, bool] = {}
        if profile == DEPLOYMENT_PROFILE_VDS:
            required_floor = {
                "auth_enabled": True,
                "auth_required": True,
                "desktop_mode": False,
            }
        elif profile == DEPLOYMENT_PROFILE_DESKTOP_PROTECTED:
            required_floor = {
                "auth_enabled": True,
                "auth_required": True,
            }

        contradictions = [
            f"{field}={getattr(self, field)!r} contradicts {profile} profile (requires {desired!r})"
            for field, desired in required_floor.items()
            if field in explicit_fields and getattr(self, field) is not desired
        ]
        if contradictions:
            raise ValueError("Invalid deployment profile configuration: " + "; ".join(contradictions))
        for field, desired in required_floor.items():
            setattr(self, field, desired)
        return self

    @model_validator(mode="after")
    def _validate_tg_auth_mode(self) -> Settings:
        """Fail fast when ``TG_AUTH_MODE`` is not ``legacy`` or ``oidc``."""
        if self.tg_auth_mode not in ("legacy", "oidc"):
            raise ValueError(
                f"TG_AUTH_MODE must be 'legacy' or 'oidc', got {self.tg_auth_mode!r}"
            )
        return self

    # ── Community service plugins flag ────────────────────────────────────────
    # When ``True``, the community plugin source may yield ``kind=service``
    # packages (out-of-process plugins).  Default ``False`` — community
    # service plugins are unsigned and run as subprocesses, so they require
    # an explicit opt-in with sandbox caps (5s call timeout, best-effort
    # memory limit).  Data plugins (``kind=data``) are unaffected and stay
    # gated by ``STITCH_COMMUNITY_ENABLED``.
    community_services: bool = Field(
        False,
        validation_alias=AliasChoices(
            "community_services", "STITCH_COMMUNITY_SERVICES"
        ),
    )

    # ── Paths ─────────────────────────────────────────────────────────────────
    profiles_dir: str = str(REPO_ROOT / "profiles")
    cloakbrowser_dir: str = str(REPO_ROOT / "resources" / "cloakbrowser")

    # ── Helpers ───────────────────────────────────────────────────────────────
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached singleton — safe to call from anywhere."""
    return Settings()


def get_database_path() -> Path:
    """Extract the SQLite database file path from database_url."""
    url = get_settings().database_url
    # sqlite+aiosqlite:///path/to/stitch.db → /path/to/stitch.db
    if ":///" in url:
        return Path(url.split(":///", 1)[1])
    return _app_data_dir() / "stitch-manager" / "stitch.db"
