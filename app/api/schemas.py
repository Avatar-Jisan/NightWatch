"""Official response shapes and helper constructors."""

from __future__ import annotations

from typing import Any


def ack_response() -> dict[str, Any]:
    """Return the exact canonical ACK response for non-money events."""
    return {
        "decision": "ACK",
        "reason_codes": ["NONE"],
        "matched_rules": [],
        "actions": [],
    }


def error_response(error_code: str) -> dict[str, str]:
    """Return the exact error JSON body."""
    return {"error": error_code}
