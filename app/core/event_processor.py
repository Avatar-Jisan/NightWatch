"""Core event processor dispatching sequenced events to rules, verdicts, or bank pipeline."""

from __future__ import annotations

from typing import Any

from app.api.schemas import ack_response, error_response
from app.banking.analyst_verdict import apply_analyst_verdict
from app.banking.bank_pipeline import run_money_pipeline
from app.core.exceptions import CompilationError
from app.engine.rule_compiler import compile_ruleset
from app.models.event import MONEY_EVENT_TYPES, parse_timestamp
from app.models.session import HistoryEntry, SessionState


def process_event(session: SessionState, event: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Process one validated, in-sequence event against an isolated SessionState."""
    ev_type: str = event["type"]

    if ev_type == "RULES_UPDATE":
        try:
            compiled = compile_ruleset(event["rules"])
        except CompilationError:
            # Keep previous active ruleset; still consumes seq turn and returns 422.
            return 422, error_response("COMPILATION_FAILED")
        session.ruleset = compiled
        return 200, ack_response()

    if ev_type == "SESSION_END":
        return 200, ack_response()

    event_ts = parse_timestamp(event["ts"])
    ts_epoch = int(event_ts.timestamp())

    if ev_type == "ANALYST_VERDICT":
        apply_analyst_verdict(session, event)
        session.history.append(
            HistoryEntry(
                seq=event["seq"],
                type=ev_type,
                ts=event_ts,
                ts_epoch_sec=ts_epoch,
                raw=event,
            )
        )
        return 200, ack_response()

    if ev_type in MONEY_EVENT_TYPES:
        body = run_money_pipeline(session, event, event_ts)
        session.history.append(
            HistoryEntry(
                seq=event["seq"],
                type=ev_type,
                ts=event_ts,
                ts_epoch_sec=ts_epoch,
                raw=event,
            )
        )
        return 200, body

    # Non-money domain events: LOGIN, SIM_SWAP, DEVICE_CHANGE, PASSWORD_RESET, BENEFICIARY_ADD.
    session.history.append(
        HistoryEntry(
            seq=event["seq"],
            type=ev_type,
            ts=event_ts,
            ts_epoch_sec=ts_epoch,
            raw=event,
        )
    )
    return 200, ack_response()
