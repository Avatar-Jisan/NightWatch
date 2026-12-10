"""Hourly analyst hold capacity tracking (Dhaka clock)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.models.session import SessionState

DHAKA_TZ = timezone(timedelta(hours=6))


def dhaka_hour_bucket(ts: datetime):
    """Return (dhaka_date, dhaka_hour) bucket for capacity accounting."""
    dt = ts.astimezone(DHAKA_TZ)
    return (dt.date(), dt.hour)


def try_consume_hold_capacity(session: SessionState, ts: datetime) -> bool:
    """Consume one analyst hold slot for the event's Dhaka hour if available."""
    bucket = dhaka_hour_bucket(ts)
    used = session.hourly_hold_counts.get(bucket, 0)
    if used >= session.hold_capacity_per_hour:
        return False
    session.hourly_hold_counts[bucket] = used + 1
    return True
