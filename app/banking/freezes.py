"""Account freeze management."""

from __future__ import annotations

from typing import Any

from app.models.session import SessionState


def is_account_frozen(session: SessionState, account_id: str) -> bool:
    """Return True if the account is currently frozen for the rest of the night."""
    return session.accounts[account_id].frozen


def freeze_account(session: SessionState, account_id: str) -> list[dict[str, Any]]:
    """Freeze the account permanently for the night and return the FREEZE action."""
    session.accounts[account_id].frozen = True
    return [{"type": "FREEZE", "account_id": account_id}]
