"""Isolated per-session state models."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from app.models.compiled_rule import CompiledRuleset


@dataclass
class AccountRecord:
    """Financial state of a single Byte City Bank account for one night."""

    account_id: str
    customer_id: str
    opening_balance: int
    available_balance: int
    frozen: bool = False


@dataclass
class HoldRecord:
    """An unresolved HOLD reservation on an account."""

    seq: int
    account_id: str
    amount: int
    is_internal: bool = False
    recipient_account_id: str | None = None


@dataclass
class StoredResult:
    """Cached response for a processed sequence number (200 or 422)."""

    canonical_payload: str
    status_code: int
    body: dict[str, Any]


@dataclass
class BufferedEntry:
    """An out-of-order event waiting for an earlier missing sequence."""

    seq: int
    canonical_payload: str
    event: dict[str, Any]
    future: asyncio.Future[tuple[int, dict[str, Any]]]
    arrived_at_monotonic: float


@dataclass
class HistoryEntry:
    """A processed event stored in chronological/seq order for feature lookup."""

    seq: int
    type: str
    ts: datetime
    ts_epoch_sec: int
    raw: dict[str, Any]


@dataclass
class SessionState:
    """Complete isolated state for a single simulated banking night."""

    session_id: str
    night_start: datetime
    night_end: datetime
    hold_capacity_per_hour: int
    gap_timeout_ms: int
    accounts: dict[str, AccountRecord]
    ruleset: CompiledRuleset
    open_holds: dict[int, HoldRecord] = field(default_factory=dict)
    resolved_holds: set[int] = field(default_factory=set)
    confirmed_fraud_payees: set[str] = field(default_factory=set)
    hourly_hold_counts: dict[tuple[date, int], int] = field(default_factory=dict)
    history: list[HistoryEntry] = field(default_factory=list)
    events_by_seq: dict[int, dict[str, Any]] = field(default_factory=dict)
    next_seq: int = 1
    processed_responses: dict[int, StoredResult] = field(default_factory=dict)
    skipped_seqs: set[int] = field(default_factory=set)
    waiting_buffer: dict[int, BufferedEntry] = field(default_factory=dict)
    gap_timer_handle: asyncio.TimerHandle | None = None
    gap_wait_started_at: float | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
