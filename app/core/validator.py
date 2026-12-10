"""Strict request validation mapped to official Night Watch error codes."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.core.exceptions import ValidationError
from app.models.event import (
    ALL_EVENT_TYPES,
    MONEY_EVENT_TYPES,
    VALID_AGE_BANDS,
    VALID_DECISIONS,
    VALID_ENTRY_MODES,
    VALID_FRAUD_REASONS,
    VALID_RAILS,
    VALID_SEGMENTS,
    VALID_VERDICTS,
    parse_timestamp,
)
from app.models.session import SessionState


def _is_int(value: Any) -> bool:
    """Return True iff value is a JSON integer (excluding Python bool)."""
    return type(value) is int


def _require_key(obj: dict[str, Any], key: str) -> Any:
    if key not in obj or obj[key] is None:
        raise ValidationError("MISSING_FIELD", key)
    return obj[key]


def _require_str(obj: dict[str, Any], key: str, *, non_empty: bool = False) -> str:
    val = _require_key(obj, key)
    if not isinstance(val, str):
        raise ValidationError("INVALID_FIELD", f"{key} must be string")
    if non_empty and val == "":
        raise ValidationError("INVALID_FIELD", f"{key} must be non-empty")
    return val


def _require_int(obj: dict[str, Any], key: str, *, min_val: int | None = None) -> int:
    val = _require_key(obj, key)
    if not _is_int(val):
        raise ValidationError("INVALID_FIELD", f"{key} must be integer")
    if min_val is not None and val < min_val:
        raise ValidationError("INVALID_FIELD", f"{key} must be >= {min_val}")
    return val


def _require_bool(obj: dict[str, Any], key: str) -> bool:
    val = _require_key(obj, key)
    if type(val) is not bool:
        raise ValidationError("INVALID_FIELD", f"{key} must be boolean")
    return val


def _require_enum(obj: dict[str, Any], key: str, allowed: frozenset[str]) -> str:
    val = _require_str(obj, key)
    if val not in allowed:
        raise ValidationError("INVALID_FIELD", f"{key} invalid enum value {val!r}")
    return val


def _require_dict(obj: dict[str, Any], key: str) -> dict[str, Any]:
    val = _require_key(obj, key)
    if not isinstance(val, dict):
        raise ValidationError("INVALID_FIELD", f"{key} must be object")
    return val


def _require_timestamp(obj: dict[str, Any], key: str) -> str:
    val = _require_str(obj, key, non_empty=True)
    try:
        parse_timestamp(val)
    except ValueError as exc:
        raise ValidationError("INVALID_FIELD", f"{key} invalid timestamp") from exc
    return val


def _validate_optional_memo(obj: dict[str, Any]) -> None:
    if "memo" in obj and obj["memo"] is not None:
        if not isinstance(obj["memo"], str):
            raise ValidationError("INVALID_FIELD", "memo must be string or null")


def _validate_date_or_null(obj: dict[str, Any], key: str) -> None:
    if key not in obj:
        raise ValidationError("MISSING_FIELD", key)
    val = obj[key]
    if val is None:
        return
    if not isinstance(val, str) or len(val) != 10:
        raise ValidationError("INVALID_FIELD", f"{key} must be YYYY-MM-DD or null")
    try:
        date.fromisoformat(val)
    except ValueError as exc:
        raise ValidationError("INVALID_FIELD", f"{key} invalid date") from exc


def _validate_customer(obj: dict[str, Any]) -> None:
    cust = _require_dict(obj, "customer")
    _require_str(cust, "id", non_empty=True)
    _require_enum(cust, "segment", VALID_SEGMENTS)
    _require_enum(cust, "age_band", VALID_AGE_BANDS)
    _require_int(cust, "account_age_days", min_val=0)
    _require_int(cust, "last_active_days", min_val=0)
    _require_int(cust, "avg_monthly_out", min_val=0)
    _require_str(cust, "home_geo")


def _validate_ruleset(obj: dict[str, Any], key: str) -> None:
    ruleset = _require_dict(obj, key)
    _require_str(ruleset, "version")
    default = _require_dict(ruleset, "default")
    _require_enum(default, "decision", VALID_DECISIONS)
    _require_enum(default, "reason", VALID_FRAUD_REASONS)
    rules = _require_key(ruleset, "rules")
    if not isinstance(rules, list):
        raise ValidationError("INVALID_FIELD", f"{key}.rules must be array")
    for idx, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise ValidationError("INVALID_FIELD", f"{key}.rules[{idx}] must be object")
        _require_str(rule, "id", non_empty=True)
        _require_int(rule, "priority")
        _require_bool(rule, "enabled")
        _require_str(rule, "text")


def validate_event_structure(data: dict[str, Any]) -> None:
    """Validate envelope and event-type-specific schema before session state access."""
    _require_str(data, "session_id", non_empty=True)
    _require_int(data, "seq", min_val=1)
    event_type = _require_str(data, "type", non_empty=True)
    if event_type not in ALL_EVENT_TYPES:
        raise ValidationError("UNKNOWN_TYPE", event_type)
    _require_timestamp(data, "ts")
    _require_timestamp(data, "received_at")

    if event_type == "SESSION_START":
        if data["seq"] != 1:
            raise ValidationError("INVALID_FIELD", "SESSION_START must have seq=1")
        cfg = _require_dict(data, "config")
        _require_timestamp(cfg, "night_start")
        _require_timestamp(cfg, "night_end")
        _require_int(cfg, "hold_capacity_per_hour", min_val=0)
        _require_int(cfg, "gap_timeout_ms", min_val=0)
        accounts = _require_key(cfg, "accounts")
        if not isinstance(accounts, list):
            raise ValidationError("INVALID_FIELD", "config.accounts must be array")
        for idx, acc in enumerate(accounts):
            if not isinstance(acc, dict):
                raise ValidationError("INVALID_FIELD", f"config.accounts[{idx}] must be object")
            _require_str(acc, "account_id", non_empty=True)
            _require_str(acc, "customer_id", non_empty=True)
            _require_int(acc, "balance", min_val=0)
        _validate_ruleset(cfg, "rules")

    elif event_type == "SESSION_END":
        pass

    elif event_type == "RULES_UPDATE":
        _validate_ruleset(data, "rules")

    elif event_type == "ANALYST_VERDICT":
        _require_int(data, "ref_seq", min_val=1)
        _require_enum(data, "verdict", VALID_VERDICTS)

    elif event_type == "BENEFICIARY_ADD":
        _validate_customer(data)
        ben = _require_dict(data, "beneficiary")
        _require_str(ben, "account_id", non_empty=True)
        _require_str(ben, "bank")
        _require_str(ben, "name")

    elif event_type == "BILL_PAY":
        _validate_customer(data)
        _require_str(data, "account_id", non_empty=True)
        _require_int(data, "amount", min_val=1)
        _require_str(data, "biller_category")

    elif event_type == "CARD_TXN":
        _validate_customer(data)
        _require_str(data, "account_id", non_empty=True)
        _require_int(data, "amount", min_val=1)
        _require_str(data, "card_id", non_empty=True)
        merchant = _require_dict(data, "merchant")
        _require_str(merchant, "id", non_empty=True)
        _require_str(merchant, "category")
        _require_str(merchant, "country")
        _require_enum(data, "entry_mode", VALID_ENTRY_MODES)

    elif event_type == "DEVICE_CHANGE":
        _validate_customer(data)
        _require_str(data, "old_device_id", non_empty=True)
        _require_str(data, "new_device_id", non_empty=True)

    elif event_type == "LOGIN":
        _validate_customer(data)
        _require_str(data, "device_id", non_empty=True)
        _require_str(data, "geo")
        _require_bool(data, "success")

    elif event_type == "MFS_CASHOUT":
        _validate_customer(data)
        _require_str(data, "account_id", non_empty=True)
        _require_int(data, "amount", min_val=1)
        _require_str(data, "agent_id", non_empty=True)
        _require_str(data, "geo")
        _validate_optional_memo(data)

    elif event_type == "PASSWORD_RESET":
        _validate_customer(data)
        _require_str(data, "device_id", non_empty=True)
        _require_str(data, "method")

    elif event_type == "REMITTANCE_IN":
        _validate_customer(data)
        _require_str(data, "account_id", non_empty=True)
        _require_int(data, "amount", min_val=1)
        _require_str(data, "source_country")

    elif event_type == "SALARY_CREDIT":
        _validate_customer(data)
        _require_str(data, "account_id", non_empty=True)
        _require_int(data, "amount", min_val=1)
        _require_str(data, "source")

    elif event_type == "SIM_SWAP":
        _validate_customer(data)

    elif event_type == "TRANSFER":
        _validate_customer(data)
        _require_str(data, "account_id", non_empty=True)
        _require_int(data, "amount", min_val=1)
        _require_enum(data, "rail", VALID_RAILS)
        _require_str(data, "device_id", non_empty=True)
        _require_str(data, "geo")
        cp = _require_dict(data, "counterparty")
        _require_str(cp, "account_id", non_empty=True)
        _require_str(cp, "bank")
        _require_str(cp, "name")
        _validate_date_or_null(cp, "first_seen")
        _validate_optional_memo(data)


def validate_session_accounts(session: SessionState, data: dict[str, Any]) -> None:
    """Validate account references against session config.accounts."""
    event_type = data["type"]
    if event_type in MONEY_EVENT_TYPES:
        if data["account_id"] not in session.accounts:
            raise ValidationError("UNKNOWN_ACCOUNT", data["account_id"])
        if event_type == "TRANSFER" and data["rail"] == "INTERNAL":
            cp_acc = data["counterparty"]["account_id"]
            if cp_acc not in session.accounts:
                raise ValidationError("UNKNOWN_ACCOUNT", cp_acc)
