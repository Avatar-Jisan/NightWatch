"""Session lifecycle management with strict per-session isolation."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from app.api.schemas import ack_response, error_response
from app.core.exceptions import CompilationError, ConflictError, ValidationError
from app.models.compiled_rule import CompiledRuleset
from app.models.event import canonical_payload, parse_timestamp
from app.models.session import AccountRecord, SessionState, StoredResult

RulesetCompiler = Callable[[dict[str, Any]], CompiledRuleset]


class SessionManager:
    """Stores isolated SessionState instances indexed by session_id."""

    def __init__(self, compile_ruleset: RulesetCompiler) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._lock = asyncio.Lock()
        self._compile_ruleset = compile_ruleset

    async def get_session(self, session_id: str) -> SessionState:
        """Return an existing session or raise UNKNOWN_SESSION."""
        async with self._lock:
            session = self._sessions.get(session_id)
        if session is None:
            raise ValidationError("UNKNOWN_SESSION", session_id)
        return session

    async def start_session(self, event: dict[str, Any], canonical: str) -> tuple[int, dict[str, Any]]:
        """Initialize a new session on seq=1, or handle idempotent/conflict replays."""
        session_id: str = event["session_id"]

        async with self._lock:
            existing = self._sessions.get(session_id)
            if existing is None:
                session = self._build_initial_session(event, canonical)
                self._sessions[session_id] = session
                stored = session.processed_responses[1]
                return stored.status_code, stored.body

        # Session already exists: check seq=1 idempotency/mismatch under session lock.
        async with existing.lock:
            stored = existing.processed_responses.get(1)
            if stored is not None:
                if stored.canonical_payload == canonical:
                    return stored.status_code, stored.body
                raise ConflictError("PAYLOAD_MISMATCH", "seq 1 payload mismatch")
            raise ConflictError("STALE_SEQ", "seq 1 already passed")

    def _build_initial_session(self, event: dict[str, Any], canonical: str) -> SessionState:
        cfg = event["config"]
        accounts: dict[str, AccountRecord] = {}
        for acc in cfg["accounts"]:
            accounts[acc["account_id"]] = AccountRecord(
                account_id=acc["account_id"],
                customer_id=acc["customer_id"],
                opening_balance=acc["balance"],
                available_balance=acc["balance"],
                frozen=False,
            )

        rules_obj = cfg["rules"]
        try:
            compiled = self._compile_ruleset(rules_obj)
            status_code = 200
            body = ack_response()
        except CompilationError:
            compiled = CompiledRuleset(
                version=rules_obj["version"],
                default_decision=rules_obj["default"]["decision"],
                default_reason=rules_obj["default"]["reason"],
                rules=(),
                all_referenced_facts=frozenset(),
            )
            status_code = 422
            body = error_response("COMPILATION_FAILED")

        session = SessionState(
            session_id=event["session_id"],
            night_start=parse_timestamp(cfg["night_start"]),
            night_end=parse_timestamp(cfg["night_end"]),
            hold_capacity_per_hour=cfg["hold_capacity_per_hour"],
            gap_timeout_ms=cfg["gap_timeout_ms"],
            accounts=accounts,
            ruleset=compiled,
            next_seq=2,
        )
        session.events_by_seq[1] = event
        session.processed_responses[1] = StoredResult(
            canonical_payload=canonical,
            status_code=status_code,
            body=body,
        )
        return session
