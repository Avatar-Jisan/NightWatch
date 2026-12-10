"""Analyst verdict handling for resolving open holds and confirming fraud payees."""

from __future__ import annotations

from typing import Any

from app.banking.ledger import credit_account
from app.models.session import SessionState


def apply_analyst_verdict(session: SessionState, event: dict[str, Any]) -> None:
    """Apply an ANALYST_VERDICT event to open holds and confirmed_fraud_payees."""
    ref_seq: int = event["ref_seq"]
    verdict: str = event["verdict"]

    # Resolve open hold if ref_seq is currently an unresolved HOLD.
    hold = session.open_holds.pop(ref_seq, None)
    if hold is not None:
        session.resolved_holds.add(ref_seq)
        if verdict == "FRAUD":
            # Release reserved funds back to sender.
            credit_account(session, hold.account_id, hold.amount)
        elif verdict == "LEGIT":
            # Capture reserved funds (already deducted from sender's available_balance);
            # for INTERNAL transfers, credit the receiving A- account now.
            if hold.is_internal and hold.recipient_account_id is not None:
                credit_account(session, hold.recipient_account_id, hold.amount)

    # A FRAUD verdict on any TRANSFER confirms the payee as fraudulent for the rest of the night.
    if verdict == "FRAUD":
        ref_event = session.events_by_seq.get(ref_seq)
        if ref_event is not None and ref_event.get("type") == "TRANSFER":
            cp_acc = ref_event["counterparty"]["account_id"]
            session.confirmed_fraud_payees.add(cp_acc)
