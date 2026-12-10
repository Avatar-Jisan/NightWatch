"""Event constants, enums, and canonical payload serialization."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

MONEY_IN_TYPES: frozenset[str] = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT_TYPES: frozenset[str] = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
MONEY_EVENT_TYPES: frozenset[str] = MONEY_IN_TYPES | MONEY_OUT_TYPES

ALL_EVENT_TYPES: frozenset[str] = MONEY_EVENT_TYPES | frozenset({
    "SESSION_START",
    "SESSION_END",
    "RULES_UPDATE",
    "ANALYST_VERDICT",
    "BENEFICIARY_ADD",
    "DEVICE_CHANGE",
    "LOGIN",
    "PASSWORD_RESET",
    "SIM_SWAP",
})

VALID_RAILS: frozenset[str] = frozenset({"NPSB", "BEFTN", "RTGS", "INTERNAL"})
VALID_ENTRY_MODES: frozenset[str] = frozenset({"ONLINE", "POS"})
VALID_VERDICTS: frozenset[str] = frozenset({"FRAUD", "LEGIT"})

VALID_SEGMENTS: frozenset[str] = frozenset({
    "STUDENT",
    "SALARIED",
    "BUSINESS",
    "ELDERLY",
    "EXPAT_FAMILY",
    "GENERAL",
})
VALID_AGE_BANDS: frozenset[str] = frozenset({"18-25", "26-35", "36-45", "46-59", "60+"})

VALID_DECISIONS: frozenset[str] = frozenset({"APPROVE", "HOLD", "DECLINE"})
VALID_FRAUD_REASONS: frozenset[str] = frozenset({
    "ACCOUNT_TAKEOVER",
    "MULE_ACTIVITY",
    "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING",
    "DORMANT_REACTIVATION",
    "NONE",
})


def canonical_payload(payload: dict[str, Any]) -> str:
    """Serialize an event payload deterministically while preserving JSON types.

    json.dumps preserves Python bool vs int vs float vs str vs None distinctions
    and sorts dictionary keys recursively, making exact payload comparison
    for idempotency and PAYLOAD_MISMATCH reliable.
    """
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def parse_timestamp(ts_str: str) -> datetime:
    """Parse an ISO-8601 timestamp string into a timezone-aware datetime."""
    dt = datetime.fromisoformat(ts_str)
    if dt.tzinfo is None:
        raise ValueError("Timestamp missing timezone offset")
    return dt
