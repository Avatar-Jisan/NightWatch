"""Official 7-step Bank Decision Pipeline (Problem Statement §10.2)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.banking.freezes import freeze_account, is_account_frozen
from app.banking.holds import try_consume_hold_capacity
from app.banking.ledger import apply_approved_debit, credit_account, reserve_hold
from app.engine.fact_engine import compute_facts_for_event
from app.engine.rule_evaluator import evaluate_ruleset
from app.models.event import MONEY_IN_TYPES
from app.models.session import SessionState


def _format_fact_value(val: Any) -> str:
    if val is None:
        return "null"
    if type(val) is bool:
        return "true" if val else "false"
    return str(val)


def _build_explanation(
    decision: str,
    reason_codes: list[str],
    matched_rules: list[str],
    actions: list[dict[str, Any]],
    facts: dict[str, Any],
) -> str:
    rules_part = ", ".join(matched_rules) if matched_rules else "default"
    reasons_part = ", ".join(reason_codes)
    facts_part = ", ".join(f"{k}={_format_fact_value(v)}" for k, v in facts.items())
    action_part = "; account frozen" if actions else ""
    if facts_part:
        return f"{decision} by {rules_part} ({reasons_part}){action_part}; facts: {facts_part}."
    return f"{decision} by {rules_part} ({reasons_part}){action_part}."


def run_money_pipeline(
    session: SessionState,
    event: dict[str, Any],
    event_ts: datetime,
) -> dict[str, Any]:
    """Execute steps 1-7 of the official Bank Decision Pipeline for a money event."""
    ev_type: str = event["type"]
    account_id: str = event["account_id"]
    amount: int = event["amount"]

    # Step 1: Money coming in (SALARY_CREDIT, REMITTANCE_IN).
    if ev_type in MONEY_IN_TYPES:
        balance_after = credit_account(session, account_id, amount)
        return {
            "decision": "APPROVE",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
            "balance_after": balance_after,
            "explanation": f"APPROVE incoming {ev_type} credit of {amount} Taka to {account_id}.",
        }

    # Step 2: Frozen account.
    if is_account_frozen(session, account_id):
        balance_after = session.accounts[account_id].available_balance
        return {
            "decision": "DECLINE",
            "reason_codes": ["ACCOUNT_FROZEN"],
            "matched_rules": [],
            "actions": [],
            "balance_after": balance_after,
            "explanation": f"DECLINE {ev_type} of {amount} Taka: account {account_id} is frozen (ACCOUNT_FROZEN).",
        }

    # Step 3: Insufficient funds.
    avail = session.accounts[account_id].available_balance
    if avail < amount:
        return {
            "decision": "DECLINE",
            "reason_codes": ["INSUFFICIENT_FUNDS"],
            "matched_rules": [],
            "actions": [],
            "balance_after": avail,
            "explanation": f"DECLINE {ev_type} of {amount} Taka: available balance {avail} is below amount (INSUFFICIENT_FUNDS).",
        }

    # Step 4: Rule engine.
    eval_lookup, response_facts = compute_facts_for_event(
        session, session.ruleset, event, event_ts
    )
    ev_res = evaluate_ruleset(session.ruleset, eval_lookup)
    decision = ev_res.decision
    reason_codes = list(ev_res.reason_codes)
    matched_rules = list(ev_res.matched_rules)

    # Step 5: Hold capacity.
    if decision == "HOLD":
        if not try_consume_hold_capacity(session, event_ts):
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]

    # Step 6: Freeze.
    actions: list[dict[str, Any]] = []
    if decision == "DECLINE" and ev_res.should_freeze:
        actions = freeze_account(session, account_id)

    # Step 7: Apply financial effect and compute balance_after.
    is_internal = ev_type == "TRANSFER" and event["rail"] == "INTERNAL"
    recipient_id = event["counterparty"]["account_id"] if is_internal else None

    if decision == "APPROVE":
        balance_after = apply_approved_debit(
            session,
            account_id,
            amount,
            is_internal=is_internal,
            recipient_account_id=recipient_id,
        )
    elif decision == "HOLD":
        balance_after = reserve_hold(
            session,
            event["seq"],
            account_id,
            amount,
            is_internal=is_internal,
            recipient_account_id=recipient_id,
        )
    else:
        balance_after = session.accounts[account_id].available_balance

    explanation = _build_explanation(
        decision, reason_codes, matched_rules, actions, response_facts
    )
    return {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched_rules,
        "actions": actions,
        "balance_after": balance_after,
        "facts": response_facts,
        "explanation": explanation,
    }
