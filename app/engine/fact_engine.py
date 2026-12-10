"""Fact engine computing event.* fields, built-in facts, and referenced f.* features."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.banking.holds import DHAKA_TZ
from app.engine.feature_engine import compute_feature, get_dotted_field
from app.engine.rule_parser import KNOWN_TABLE_FACTS
from app.models.compiled_rule import (
    AllCondition,
    AnyCondition,
    CompiledRuleset,
    Condition,
    FactCondition,
    NotCondition,
)
from app.models.event import MONEY_OUT_TYPES
from app.models.session import SessionState


def _collect_all_fact_names(cond: Condition, out: set[str]) -> None:
    if isinstance(cond, FactCondition):
        out.add(cond.fact)
    elif isinstance(cond, (AllCondition, AnyCondition)):
        for child in cond.children:
            _collect_all_fact_names(child, out)
    elif isinstance(cond, NotCondition):
        _collect_all_fact_names(cond.child, out)


def compute_builtin_fact(
    name: str,
    session: SessionState,
    event: dict[str, Any],
    event_ts: datetime,
) -> Any:
    """Compute one of the 8 built-in facts defined in Rule Language §2."""
    ev_type = event["type"]

    if name == "account.balance":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        return session.accounts[event["account_id"]].available_balance

    if name == "txn.hour":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        return event_ts.astimezone(DHAKA_TZ).hour

    if name == "txn.geo_is_home":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        geo = event.get("geo")
        if geo is None:
            return None
        return geo == event["customer"]["home_geo"]

    if name == "txn.amount_pct_of_monthly_avg":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        avg = max(1, event["customer"]["avg_monthly_out"])
        return (event["amount"] * 100) // avg

    if name == "counterparty.is_new":
        if ev_type != "TRANSFER":
            return None
        return event["counterparty"]["first_seen"] is None

    if name == "counterparty.first_seen_days":
        if ev_type != "TRANSFER":
            return None
        fs = event["counterparty"]["first_seen"]
        if fs is None:
            return None
        dhaka_date = event_ts.astimezone(DHAKA_TZ).date()
        return (dhaka_date - date.fromisoformat(fs)).days

    if name == "counterparty.confirmed_fraud":
        if ev_type != "TRANSFER":
            return None
        return event["counterparty"]["account_id"] in session.confirmed_fraud_payees

    if name == "counterparty.mins_since_beneficiary_add":
        if ev_type != "TRANSFER":
            return None
        cust_id = event["customer"]["id"]
        cp_acc = event["counterparty"]["account_id"]
        cur_epoch = int(event_ts.timestamp())
        for h in reversed(session.history):
            if h.type != "BENEFICIARY_ADD":
                continue
            h_cust = get_dotted_field(h.raw, "customer.id")
            h_ben = get_dotted_field(h.raw, "beneficiary.account_id")
            if (
                type(h_cust) is str
                and h_cust == cust_id
                and type(h_ben) is str
                and h_ben == cp_acc
            ):
                return (cur_epoch - h.ts_epoch_sec) // 60
        return None

    return None


def compute_facts_for_event(
    session: SessionState,
    ruleset: CompiledRuleset,
    event: dict[str, Any],
    event_ts: datetime,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Compute (eval_lookup, response_facts) for an event reaching the rule engine."""
    needed_all: set[str] = set()
    for rule in ruleset.rules:
        _collect_all_fact_names(rule.when, needed_all)

    eval_lookup: dict[str, Any] = {}
    response_facts: dict[str, Any] = {}
    cur_epoch = int(event_ts.timestamp())

    for fact_name in needed_all:
        if fact_name.startswith("event."):
            val = get_dotted_field(event, fact_name[len("event.") :])
            eval_lookup[fact_name] = val
        elif fact_name.startswith("f."):
            val = compute_feature(fact_name, session.history, event, cur_epoch)
            eval_lookup[fact_name] = val
            if fact_name in KNOWN_TABLE_FACTS:
                response_facts[fact_name] = val
        elif fact_name in KNOWN_TABLE_FACTS:
            val = compute_builtin_fact(fact_name, session, event, event_ts)
            eval_lookup[fact_name] = val
            response_facts[fact_name] = val
        else:
            # Unknown fact outside keyword table: always missing (None).
            eval_lookup[fact_name] = None

    return eval_lookup, response_facts
