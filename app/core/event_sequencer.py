"""Event sequencer handling out-of-order buffering, gap timeouts, idempotency, and stale seqs."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from app.core.exceptions import ConflictError
from app.models.session import BufferedEntry, SessionState, StoredResult

EventProcessorFn = Callable[[SessionState, dict[str, Any]], tuple[int, dict[str, Any]]]

# Safety cap below the 8-second HTTP request timeout so buffered events never hang past 8s.
MAX_BUFFER_WAIT_SECONDS = 6.5


class EventSequencer:
    """Orders incoming events per session by seq without blocking other sessions."""

    def __init__(self, process_event: EventProcessorFn) -> None:
        self._process_event = process_event
        self._timer_generations: dict[str, int] = {}

    async def submit(
        self,
        session: SessionState,
        event: dict[str, Any],
        canonical: str,
    ) -> tuple[int, dict[str, Any]]:
        """Process an event in seq order, buffer out-of-order events, or replay cached results."""
        seq: int = event["seq"]

        async with session.lock:
            # 1. Exact idempotency / payload mismatch check for already processed seq.
            stored = session.processed_responses.get(seq)
            if stored is not None:
                if stored.canonical_payload == canonical:
                    return stored.status_code, stored.body
                raise ConflictError("PAYLOAD_MISMATCH", f"seq {seq} payload mismatch")

            # 2. Stale seq check (permanently skipped or already passed).
            if seq in session.skipped_seqs or seq < session.next_seq:
                raise ConflictError("STALE_SEQ", f"seq {seq} is stale (next_seq={session.next_seq})")

            # 3. In-order arrival!
            if seq == session.next_seq:
                self._cancel_gap_timer(session)
                status_code, body = self._execute_and_store(session, seq, event, canonical)
                session.next_seq = seq + 1
                self._drain_contiguous(session)
                if session.waiting_buffer:
                    self._schedule_gap_timer(session)
                return status_code, body

            # 4. Out-of-order arrival (seq > session.next_seq).
            existing_buf = session.waiting_buffer.get(seq)
            if existing_buf is not None:
                if existing_buf.canonical_payload != canonical:
                    raise ConflictError("PAYLOAD_MISMATCH", f"buffered seq {seq} payload mismatch")
                future = existing_buf.future
            else:
                loop = asyncio.get_running_loop()
                future = loop.create_future()
                session.waiting_buffer[seq] = BufferedEntry(
                    seq=seq,
                    canonical_payload=canonical,
                    event=event,
                    future=future,
                    arrived_at_monotonic=loop.time(),
                )
                if session.gap_timer_handle is None:
                    self._schedule_gap_timer(session)

        return await asyncio.shield(future)

    def _execute_and_store(
        self,
        session: SessionState,
        seq: int,
        event: dict[str, Any],
        canonical: str,
    ) -> tuple[int, dict[str, Any]]:
        status_code, body = self._process_event(session, event)
        session.events_by_seq[seq] = event
        session.processed_responses[seq] = StoredResult(
            canonical_payload=canonical,
            status_code=status_code,
            body=body,
        )
        return status_code, body

    def _drain_contiguous(self, session: SessionState) -> None:
        while session.next_seq in session.waiting_buffer:
            entry = session.waiting_buffer.pop(session.next_seq)
            status_code, body = self._execute_and_store(
                session, entry.seq, entry.event, entry.canonical_payload
            )
            if not entry.future.done():
                entry.future.set_result((status_code, body))
            session.next_seq += 1

    def _cancel_gap_timer(self, session: SessionState) -> None:
        if session.gap_timer_handle is not None:
            session.gap_timer_handle.cancel()
            session.gap_timer_handle = None
        session.gap_wait_started_at = None
        self._timer_generations[session.session_id] = self._timer_generations.get(session.session_id, 0) + 1

    def _schedule_gap_timer(self, session: SessionState) -> None:
        loop = asyncio.get_running_loop()
        now = loop.time()
        earliest = min(e.arrived_at_monotonic for e in session.waiting_buffer.values())
        max_remaining = max(0.05, MAX_BUFFER_WAIT_SECONDS - (now - earliest))
        delay = min(session.gap_timeout_ms / 1000.0, max_remaining)

        gen = self._timer_generations.get(session.session_id, 0) + 1
        self._timer_generations[session.session_id] = gen
        session.gap_wait_started_at = now
        session.gap_timer_handle = loop.call_later(
            delay,
            lambda s=session, g=gen: asyncio.create_task(self._on_gap_timeout(s, g)),
        )

    async def _on_gap_timeout(self, session: SessionState, expected_gen: int) -> None:
        async with session.lock:
            if self._timer_generations.get(session.session_id, 0) != expected_gen:
                return
            session.gap_timer_handle = None
            session.gap_wait_started_at = None
            if not session.waiting_buffer:
                return

            min_buffered = min(session.waiting_buffer.keys())
            for missing_seq in range(session.next_seq, min_buffered):
                session.skipped_seqs.add(missing_seq)
            session.next_seq = min_buffered
            self._drain_contiguous(session)
            if session.waiting_buffer:
                self._schedule_gap_timer(session)
