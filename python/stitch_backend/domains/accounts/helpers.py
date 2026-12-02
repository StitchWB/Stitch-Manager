"""Shared helpers for the accounts service."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from stitch_backend.domains.accounts.schemas import AccountResponse

if TYPE_CHECKING:
    from stitch_backend.domains.accounts.models import Account


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _count_cookies(cookies: str | None) -> int:
    """Count entries in the cookie jar without exposing it (non-secret metadata)."""
    if not cookies:
        return 0
    try:
        import json as _json

        parsed = _json.loads(cookies)
        if isinstance(parsed, list):
            return len(parsed)
        if isinstance(parsed, dict):
            return len(parsed)
        return 0
    except (ValueError, TypeError):
        # Non-JSON jar string ("k=v; k2=v2") — count pairs by separator.
        return len([part for part in cookies.split(";") if part.strip()])


def _to_response(
    account: Account,
    caller_uid: int | None = None,
    group_ids: list[str] | None = None,
    group_names: list[str] | None = None,
) -> AccountResponse:
    """Convert an ORM model → Pydantic response DTO.

    Delegates to the ``@model_validator`` on AccountResponse which handles
    datetime→ISO-string, JSON→string, and field-name mismatches.

    When ``caller_uid`` is given, additive ``mine`` and ``shared`` fields
    are set on the response: ``mine`` = account.owner_id == caller_uid,
    ``shared`` = account.owner_id is None.

    When ``group_ids`` / ``group_names`` are given, they are set on the
    response so the frontend can show which groups the account belongs to.
    """
    resp = AccountResponse.model_validate(account)
    # Non-secret presence flags: computed BEFORE any redaction so secretless
    # listings retain "has credential" affordances.  ``password`` is the ORM
    # column backing ``registrationPassword``.
    resp.has_token = bool(getattr(account, "token", None))
    resp.has_registration_password = bool(getattr(account, "password", None))
    resp.has_refresh_token = bool(getattr(account, "refresh_token", None))
    resp.has_session_data = bool(getattr(account, "session_data", None))
    resp.cookies_count = _count_cookies(getattr(account, "cookies", None))
    if caller_uid is not None:
        resp.mine = (account.owner_id == caller_uid)
        resp.shared = (account.owner_id is None)
    if group_ids is not None:
        resp.group_ids = group_ids
    if group_names is not None:
        resp.group_names = group_names
    return resp
