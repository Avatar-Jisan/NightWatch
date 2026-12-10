"""Financial ledger operations for credits, debits, holds, and internal transfers."""

from __future__ import annotations

from app.models.session import HoldRecord, SessionState


def credit_account(session: SessionState, account_id: str, amount: int) -> int:
    """Credit an account (even if frozen) and return its new available balance."""
    acc = session.accounts[account_id]
    acc.available_balance += amount
    return acc.available_balance


def apply_approved_debit(
    session: SessionState,
    account_id: str,
    amount: int,
    *,
    is_internal: bool = False,
    recipient_account_id: str | None = None,
) -> int:
    """Debit sender on APPROVE and credit recipient immediately if INTERNAL."""
    acc = session.accounts[account_id]
    acc.available_balance -= amount
    if is_internal and recipient_account_id is not None:
        session.accounts[recipient_account_id].available_balance += amount
    return acc.available_balance


def reserve_hold(
    session: SessionState,
    seq: int,
    account_id: str,
    amount: int,
    *,
    is_internal: bool = False,
    recipient_account_id: str | None = None,
) -> int:
    """Reserve funds for a HOLD and record the open hold by seq."""
    acc = session.accounts[account_id]
    acc.available_balance -= amount
    session.open_holds[seq] = HoldRecord(
        seq=seq,
        account_id=account_id,
        amount=amount,
        is_internal=is_internal,
        recipient_account_id=recipient_account_id,
    )
    return acc.available_balance
