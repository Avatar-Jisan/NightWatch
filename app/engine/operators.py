"""Strict JSON-typed rule operators matching Night Watch Rule Language §1.4."""

from __future__ import annotations

import unicodedata
from typing import Any


def _is_number(val: Any) -> bool:
    """Return True iff val is a JSON number (int or float, never bool)."""
    return type(val) is int or type(val) is float


def _same_json_type(a: Any, b: Any) -> bool:
    """Return True iff a and b have the same JSON type."""
    if a is None or b is None:
        return a is None and b is None
    if type(a) is bool or type(b) is bool:
        return type(a) is bool and type(b) is bool
    if _is_number(a) and _is_number(b):
        return True
    return type(a) is type(b)


def _strict_eq(a: Any, b: Any) -> bool:
    """Strict JSON equality: no bool/int coercion, exact string matching."""
    if not _same_json_type(a, b):
        return False
    return a == b


def _norm_str(s: str) -> str:
    """Unicode NFC normalization followed by lowercase."""
    return unicodedata.normalize("NFC", s).lower()


def eval_operator(fact_val: Any, op: str, target_val: Any) -> bool:
    """Evaluate a leaf operator against a fact value and target value."""
    if op == "is_missing":
        return fact_val is None

    # Every operator except is_missing is False when fact is missing or null.
    if fact_val is None:
        return False

    if op == "eq":
        if target_val is None:
            return False
        return _strict_eq(fact_val, target_val)

    if op == "neq":
        if target_val is None or not _same_json_type(fact_val, target_val):
            return False
        return not _strict_eq(fact_val, target_val)

    if op in ("gt", "gte", "lt", "lte"):
        if not (_is_number(fact_val) and _is_number(target_val)):
            return False
        if op == "gt":
            return fact_val > target_val
        if op == "gte":
            return fact_val >= target_val
        if op == "lt":
            return fact_val < target_val
        return fact_val <= target_val

    if op == "in":
        if not isinstance(target_val, list):
            return False
        return any(_strict_eq(fact_val, item) for item in target_val)

    if op == "not_in":
        if not isinstance(target_val, list):
            return False
        return not any(_strict_eq(fact_val, item) for item in target_val)

    if op == "contains_any":
        if not isinstance(fact_val, str) or not isinstance(target_val, list):
            return False
        haystack = _norm_str(fact_val)
        for item in target_val:
            if isinstance(item, str) and _norm_str(item) in haystack:
                return True
        return False

    return False
