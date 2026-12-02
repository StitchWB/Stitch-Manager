"""Auth service — password hashing, session tokens, user CRUD.

Password hashing
    stdlib :func:`hashlib.scrypt` with ``n=16384, r=8, p=1`` and a 16-byte
    salt.  The stored format is ``scrypt$<salt_hex>$<hash_hex>``.
    Verification uses :func:`hmac.compare_digest` for timing-safe
    comparison.  No new dependencies.

Session tokens
    Raw token = :func:`secrets.token_hex(32)` (64 hex chars / 32 bytes).
    Stored: ``sha256(token)`` hex (64 chars).  Sliding expiry: 7 days;
    absolute maximum lifetime: 30 days.  Raw tokens are never stored or
    logged, and explicit refresh rotates them on an interval.

Constant-time login
    When the user does not exist, a dummy scrypt hash is still computed so
    the response time of a missing-user login matches a bad-password login
    for an existing user.  This narrows (does not eliminate) user
    enumeration via timing.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError

from stitch_backend.core.exceptions import StitchError
from stitch_backend.database import commit_session_shielded

from . import roles
from .models import Session, User

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

#: scrypt CPU/memory cost — matches OWASP 2024 recommendation.
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32  # 256-bit derived key
_SALT_BYTES = 16

#: Sliding session lifetime — 7 days since the most recent refresh/use window.
SESSION_TTL = timedelta(days=7)

#: Absolute maximum session lifetime.  Sliding refreshes and explicit token
#: rotation never extend a session beyond this bound.  This is deliberately
#: separate from ``expires_at``: active use may slide the short expiry, but it
#: must not make a credential effectively immortal.
SESSION_ABSOLUTE_TTL = timedelta(days=30)

#: Sliding-window refresh threshold.  A *valid* session with less than this
#: much time remaining is extended toward a full :data:`SESSION_TTL` on use,
#: capped by :data:`SESSION_ABSOLUTE_TTL`.  Sessions idle beyond
#: ``SESSION_TTL`` still expire normally.
SESSION_REFRESH_THRESHOLD = timedelta(days=1)

#: Minimum age of the current bearer token before an explicit refresh rotates
#: it.  Rotation is intentionally interval-based rather than per-request: the
#: cookie is shared by tabs, and rotating every keepalive would create avoidable
#: parallel-tab races without a proportional security benefit.
SESSION_ROTATION_INTERVAL = timedelta(days=1)

#: Coarse cadence for persisting ``last_seen_at`` during ordinary API use.
SESSION_LAST_SEEN_UPDATE_INTERVAL = timedelta(minutes=1)

#: A pre-computed dummy hash used to keep login timing roughly constant when
#: the requested user does not exist.  Format: ``scrypt$<salt>$<hash>``.
_DUMMY_HASH = "scrypt$" + ("00" * _SALT_BYTES) + "$" + ("00" * _SCRYPT_DKLEN)

# ── Login policy (enforce_login) ──────────────────────────────────────────────

#: Settings table key for the admin-controllable login-enforcement toggle.
#: Stored as a string ("true"/"false") in the shared ``settings`` table so it
#: rides the same persistence mechanism as every other setting.
ENFORCE_LOGIN_KEY = "auth.enforce_login"

#: Default value when the setting row is absent (fresh install).  ``True``
#: preserves the v2 contract: a device with users requires login until an
#: admin explicitly opts out.
ENFORCE_LOGIN_DEFAULT = True


async def get_enforce_login(db: AsyncSession) -> bool:
    """Return the persisted ``enforce_login`` setting.

    Defaults to :data:`ENFORCE_LOGIN_DEFAULT` (``True``) when the setting
    row is absent or malformed — a fresh install keeps the v2 contract
    (users ⇒ login required) until an admin explicitly opts out.
    """
    from stitch_backend.domains.settings.models import Setting

    stmt = select(Setting).where(Setting.key == ENFORCE_LOGIN_KEY)
    result = await db.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None or row.value is None:
        return ENFORCE_LOGIN_DEFAULT
    return row.value.lower() in ("true", "1", "yes")


async def set_enforce_login(db: AsyncSession, value: bool) -> bool:
    """Persist the ``enforce_login`` setting and return the new value."""
    from datetime import UTC, datetime

    from stitch_backend.domains.settings.models import Setting

    raw = "true" if value else "false"
    now = datetime.now(UTC).isoformat()
    stmt = sqlite_insert(Setting).values(
        key=ENFORCE_LOGIN_KEY, value=raw, updated_at=now
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=["key"],
        set_={"value": raw, "updated_at": now},
    )
    await db.execute(stmt)
    await db.flush()
    return value


# ── Password hashing ──────────────────────────────────────────────────────────


def hash_password(password: str) -> str:
    """Return ``scrypt$<salt_hex>$<hash_hex>`` for *password*.

    A fresh 16-byte salt is generated per call.  The hash is 32 bytes
    (256 bits).  Output is deterministic given the same salt + password.
    """
    salt = secrets.token_bytes(_SALT_BYTES)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${salt.hex()}${derived.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Verify *password* against a stored ``scrypt$<salt>$<hash>`` string.

    Uses :func:`hmac.compare_digest` for timing-safe comparison.  Returns
    ``False`` if *stored* is malformed (logged at warning).
    """
    parts = stored.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        logger.warning("Malformed password hash — rejecting login")
        return False
    try:
        salt = bytes.fromhex(parts[1])
        expected = bytes.fromhex(parts[2])
    except ValueError:
        logger.warning("Malformed password hash (bad hex) — rejecting login")
        return False
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return hmac.compare_digest(derived, expected)


# ── Session tokens ────────────────────────────────────────────────────────────


def _hash_token(raw_token: str) -> str:
    """Return the sha256 hex of *raw_token* (what we store in the DB)."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _generate_raw_token() -> str:
    """Return a fresh raw session token (64 hex chars / 32 bytes)."""
    return secrets.token_hex(32)


async def create_session(
    db: AsyncSession,
    user_id: int,
    *,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> tuple[str, datetime]:
    """Create a new session for *user_id*; return ``(raw_token, expires_at)``.

    The raw token is returned to the caller (to set as a cookie) but only
    its sha256 hash is stored in the database.  ``user_agent``/``ip_address``
    are informational device-inventory metadata, never authorization inputs.
    """
    raw_token = _generate_raw_token()
    token_hash = _hash_token(raw_token)
    now = datetime.now(UTC)
    expires_at = now + SESSION_TTL
    db.add(
        Session(
            token_hash=token_hash,
            user_id=user_id,
            expires_at=expires_at,
            absolute_expires_at=now + SESSION_ABSOLUTE_TTL,
            last_seen_at=now,
            rotated_at=now,
            user_agent=(user_agent or "").strip()[:255] or None,
            ip_address=(ip_address or "").strip()[:64] or None,
        )
    )
    await db.flush()
    return raw_token, expires_at


def _as_utc(value: datetime) -> datetime:
    """Normalize a DB datetime to aware UTC (SQLite drops tzinfo)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def session_absolute_expiry(session: Session) -> datetime:
    """Return the hard expiry for *session*.

    Rows created before the column existed do not have a persisted absolute
    expiry; anchoring those at ``created_at + SESSION_ABSOLUTE_TTL`` upgrades
    them to the same hard cap without a destructive migration.
    """
    if session.absolute_expires_at is not None:
        return _as_utc(session.absolute_expires_at)
    return _as_utc(session.created_at) + SESSION_ABSOLUTE_TTL


def _session_expired(session: Session, now: datetime) -> bool:
    """True when either the sliding or absolute lifetime has elapsed."""
    return _as_utc(session.expires_at) <= now or session_absolute_expiry(session) <= now


def _token_rotation_due(session: Session, now: datetime) -> bool:
    rotated_at = session.rotated_at or session.created_at
    return now - _as_utc(rotated_at) >= SESSION_ROTATION_INTERVAL


async def resolve_session_with_preview(
    db: AsyncSession, raw_token: str
) -> tuple[User | None, str | None]:
    """Return ``(user, preview_role)`` for *raw_token* if session is valid.

    Single query path for session resolution.  Returns ``(None, None)`` if
    the token is empty, the session does not exist, or the session has
    expired (in which case it is deleted as a side effect, same as
    :func:`resolve_session`).

    ``preview_role`` is the raw stored value — the caller (typically
    :func:`router._current_user_optional`) is responsible for the hard
    rule: only honor it when the real user role is ``'admin'``.
    """
    if not raw_token:
        return None, None
    token_hash = _hash_token(raw_token)
    stmt = select(Session).where(Session.token_hash == token_hash)
    result = await db.execute(stmt)
    session = result.scalar_one_or_none()
    if session is None:
        return None, None
    now = datetime.now(UTC)
    # SQLite strips tzinfo on storage; normalise back to UTC for comparison.
    expires_at = _as_utc(session.expires_at)
    if _session_expired(session, now):
        # Expired — delete and treat as not authenticated.  The absolute cap
        # is enforced here too, so sliding refresh can never make a session
        # effectively immortal.
        await db.delete(session)
        await db.flush()
        return None, None

    # Sliding window: extend a valid session that is near expiry so active
    # users keep their session instead of hitting the sliding TTL mid-use.
    # The extension is capped by the absolute expiry.  A failed refresh must
    # NOT invalidate an otherwise-valid session.
    should_slide = expires_at - now < SESSION_REFRESH_THRESHOLD
    last_seen = session.last_seen_at
    should_touch = (
        last_seen is None
        or now - _as_utc(last_seen) >= SESSION_LAST_SEEN_UPDATE_INTERVAL
    )
    if should_slide or should_touch:
        try:
            if should_slide:
                session.expires_at = min(
                    now + SESSION_TTL,
                    session_absolute_expiry(session),
                )
            if should_touch:
                session.last_seen_at = now
            await commit_session_shielded(db)
        except Exception:  # noqa: BLE001 — never break a valid session
            await db.rollback()
    user_stmt = select(User).where(User.id == session.user_id)
    user_result = await db.execute(user_stmt)
    user = user_result.scalar_one_or_none()
    return user, session.preview_role


async def resolve_session(db: AsyncSession, raw_token: str) -> User | None:
    """Return the :class:`User` for *raw_token* if the session is valid.

    Returns ``None`` if the token is empty, the session does not exist, or
    the session has expired (in which case it is deleted as a side effect).

    Delegates to :func:`resolve_session_with_preview` and discards the
    ``preview_role`` — kept for callers that only need the user object.
    """
    user, _preview = await resolve_session_with_preview(db, raw_token)
    return user


async def set_session_preview_role(
    db: AsyncSession, raw_token: str, role: str | None
) -> bool:
    """Set ``preview_role`` on the session matched by *raw_token*.

    Returns ``False`` when no session row exists for *raw_token* (expired
    sessions are already deleted by :func:`resolve_session_with_preview`,
    so this covers the "session vanished" case).  Flushes the change; the
    caller is responsible for committing.
    """
    if not raw_token:
        return False
    token_hash = _hash_token(raw_token)
    stmt = select(Session).where(Session.token_hash == token_hash)
    result = await db.execute(stmt)
    session = result.scalar_one_or_none()
    if session is None:
        return False
    session.preview_role = role
    await db.flush()
    return True


async def delete_session(db: AsyncSession, raw_token: str) -> None:
    """Delete the session for *raw_token* if it exists (logout)."""
    if not raw_token:
        return
    token_hash = _hash_token(raw_token)
    stmt = delete(Session).where(Session.token_hash == token_hash)
    await db.execute(stmt)
    await db.flush()


async def list_sessions_for_user(db: AsyncSession, user_id: int) -> list[Session]:
    """Return live session rows for inventory, newest first.

    Expired rows are normally deleted lazily on use; retaining any still-present
    expired row in the inventory would be misleading, so filter them out here.
    """
    now = datetime.now(UTC)
    stmt = select(Session).where(Session.user_id == user_id).order_by(Session.id.desc())
    result = await db.execute(stmt)
    return [s for s in result.scalars().all() if not _session_expired(s, now)]


async def get_session_by_id(db: AsyncSession, session_id: int) -> Session | None:
    """Return a session row by public id, or ``None``."""
    result = await db.execute(select(Session).where(Session.id == session_id))
    return result.scalar_one_or_none()


async def get_session_by_token(db: AsyncSession, raw_token: str) -> Session | None:
    """Return the session row for a raw bearer token, or ``None``."""
    if not raw_token:
        return None
    result = await db.execute(
        select(Session).where(Session.token_hash == _hash_token(raw_token))
    )
    return result.scalar_one_or_none()


async def update_session_metadata(
    db: AsyncSession,
    raw_token: str,
    *,
    user_agent: str | None = None,
    ip_address: str | None = None,
) -> None:
    """Attach basic login-device metadata to the session for *raw_token*.

    Used by multi-step login exchanges whose shared core does not know the
    originating HTTP request.  Metadata remains informational only.
    """
    session = await get_session_by_token(db, raw_token)
    if session is None:
        return
    session.user_agent = (user_agent or "").strip()[:255] or None
    session.ip_address = (ip_address or "").strip()[:64] or None
    await db.flush()


async def delete_session_by_id(db: AsyncSession, session_id: int) -> bool:
    """Delete a session by public id; return whether a row was removed."""
    result = await db.execute(delete(Session).where(Session.id == session_id))
    await db.flush()
    return int(getattr(result, "rowcount", 0) or 0) > 0


async def delete_other_sessions(
    db: AsyncSession, user_id: int, current_raw_token: str
) -> int:
    """Delete every session for *user_id* except the current token's session."""
    current_hash = _hash_token(current_raw_token)
    result = await db.execute(
        delete(Session).where(
            Session.user_id == user_id,
            Session.token_hash != current_hash,
        )
    )
    await db.flush()
    return int(getattr(result, "rowcount", 0) or 0)


async def refresh_session(
    db: AsyncSession, raw_token: str
) -> tuple[Session, str | None] | None:
    """Refresh the sliding expiry and rotate the bearer token when due.

    Returns ``(session, new_raw_token)``.  ``new_raw_token`` is ``None`` when
    the rotation interval has not elapsed; the caller then re-issues the same
    token cookie with the refreshed expiry.  Invalid/expired sessions return
    ``None`` (and expired rows are removed, matching normal resolution).
    """
    if not raw_token:
        return None
    token_hash = _hash_token(raw_token)
    result = await db.execute(select(Session).where(Session.token_hash == token_hash))
    session = result.scalar_one_or_none()
    if session is None:
        return None

    now = datetime.now(UTC)
    if _session_expired(session, now):
        await db.delete(session)
        await db.flush()
        return None

    absolute_expiry = session_absolute_expiry(session)
    session.expires_at = min(now + SESSION_TTL, absolute_expiry)
    session.last_seen_at = now

    new_raw_token: str | None = None
    if _token_rotation_due(session, now):
        new_raw_token = _generate_raw_token()
        session.token_hash = _hash_token(new_raw_token)
        session.rotated_at = now

    await db.flush()
    return session, new_raw_token


async def delete_user_sessions(db: AsyncSession, user_id: int) -> None:
    """Delete every session belonging to *user_id* (cascade on user delete)."""
    stmt = delete(Session).where(Session.user_id == user_id)
    await db.execute(stmt)
    await db.flush()


# ── User CRUD ─────────────────────────────────────────────────────────────────


async def count_users(db: AsyncSession) -> int:
    """Return the total number of users (for ``has_users`` + last-admin guard)."""
    stmt = select(func.count()).select_from(User)
    result = await db.execute(stmt)
    return int(result.scalar_one())


async def get_user_by_username(db: AsyncSession, username: str) -> User | None:
    """Return the user with *username* or ``None``."""
    stmt = select(User).where(User.username == username)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_user_by_telegram_id(db: AsyncSession, telegram_id: int) -> User | None:
    """Return the user bound to *telegram_id* (OIDC) or ``None``."""
    stmt = select(User).where(User.telegram_id == telegram_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def get_user(db: AsyncSession, user_id: int) -> User | None:
    """Return the user with *user_id* or ``None``."""
    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_users(db: AsyncSession) -> list[User]:
    """Return all users ordered by id."""
    stmt = select(User).order_by(User.id)
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def count_admins(db: AsyncSession) -> int:
    """Return the number of users with role ``'admin'`` (last-admin guard)."""
    stmt = select(func.count()).select_from(User).where(User.role == "admin")
    result = await db.execute(stmt)
    return int(result.scalar_one())


async def create_user(
    db: AsyncSession,
    *,
    username: str,
    password: str,
    role: str = "user",
    telegram_id: int | None = None,
) -> User:
    """Create a new user.  Raises :class:`StitchError` (409) on duplicate username.

    *telegram_id* optionally binds the row to a Telegram account (OIDC).
    """
    if not roles.valid_role(role):
        raise StitchError(
            f"Invalid role: {role!r} (expected one of {roles.SELECTABLE_ROLES})"
        )
    if not username or not username.strip():
        raise StitchError("Username must not be empty")
    if not password:
        raise StitchError("Password must not be empty")
    user = User(
        username=username.strip(),
        password_hash=hash_password(password),
        role=role,
        telegram_id=telegram_id,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        raise StitchError(f"User already exists: {username}") from exc
    return user


async def update_user_role(db: AsyncSession, user_id: int, role: str) -> User:
    """Change a user's role (tier ladder: user<vip<premium<elite<admin).

    Raises :class:`StitchError` on unknown user, unknown role, or when
    demoting the last admin.
    """
    if not roles.valid_role(role):
        raise StitchError(
            f"Invalid role: {role!r} (expected one of {roles.SELECTABLE_ROLES})"
        )
    user = await get_user(db, user_id)
    if user is None:
        raise StitchError(f"User not found: {user_id}")
    if user.role == "admin" and role != "admin" and await count_admins(db) <= 1:
        raise StitchError("Cannot demote the last admin")
    user.role = role
    await db.flush()
    return user


async def delete_user(db: AsyncSession, user_id: int) -> None:
    """Delete a user by id.  Sessions cascade via the FK ondelete=CASCADE.

    Raises :class:`StitchError` if the user does not exist.
    """
    user = await get_user(db, user_id)
    if user is None:
        raise StitchError(f"User not found: {user_id}")
    # Sessions cascade via FK ondelete=CASCADE — but SQLite needs
    # foreign_keys=ON (already enabled in database.py) for this to fire.
    # Belt-and-braces: also delete explicitly so the cascade works even
    # if a future engine config disables FK enforcement.
    await delete_user_sessions(db, user_id)
    await db.delete(user)
    await db.flush()


# ── Login (constant-time-ish) ─────────────────────────────────────────────────


async def authenticate(db: AsyncSession, username: str, password: str) -> User:
    """Return the user if credentials are valid; raise :class:`StitchError` otherwise.

    When the user does not exist, a dummy scrypt hash is still verified so
    the response time of a missing-user login roughly matches a
    bad-password login for an existing user.  This narrows (does not
    eliminate) user enumeration via timing.
    """
    user = await get_user_by_username(db, username)
    stored_hash = user.password_hash if user is not None else _DUMMY_HASH
    # Always run scrypt — even on the dummy hash — so timing is roughly
    # constant regardless of whether the user exists.
    if not verify_password(password, stored_hash) or user is None:
        raise StitchError("Invalid username or password")
    return user


# ── Bootstrap ─────────────────────────────────────────────────────────────────


async def bootstrap_admin(
    db: AsyncSession, password: str, username: str = "admin"
) -> User | None:
    """Create the initial ``admin`` user (role=admin) if no admin exists.

    Returns the created user, or ``None`` if an admin already exists (so the
    bootstrap is idempotent — never overwrites an existing admin).  Non-admin
    pre-bootstrap rows (notably Telegram/OIDC users) do not block this local
    operator bootstrap path.  ``username`` defaults to the historical
    ``admin`` account name and exists for the operator CLI.
    """
    if await count_admins(db) > 0:
        return None
    logger.info("Bootstrapping initial admin user (auth_enabled=True, no admin)")
    return await create_user(db, username=username, password=password, role="admin")
