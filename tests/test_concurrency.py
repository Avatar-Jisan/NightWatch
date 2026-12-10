"""Concurrency, simultaneous account contention, and multi-session isolation tests."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.main import create_app


def _make_start(session_id: str, balance: int = 10000) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": "2026-12-10T22:00:00+06:00",
        "received_at": "2026-12-10T22:00:01+06:00",
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": 300,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": balance}],
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [],
            },
        },
    }


def _make_bill(session_id: str, seq: int, amount: int) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "BILL_PAY",
        "ts": f"2026-12-10T22:00:{seq:02d}+06:00",
        "received_at": f"2026-12-10T22:00:{seq:02d}+06:00",
        "customer": {
            "id": "C-1",
            "segment": "SALARIED",
            "age_band": "26-35",
            "account_age_days": 100,
            "last_active_days": 1,
            "avg_monthly_out": 20000,
            "home_geo": "Dhaka",
        },
        "account_id": "A-1",
        "amount": amount,
        "biller_category": "ELECTRICITY",
    }


def test_rush_hour_concurrent_balance_contention_and_session_isolation() -> None:
    async def _run() -> None:
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # Two isolated sessions sharing account ID A-1 with different balances
            await asyncio.gather(
                client.post("/decide", json=_make_start("S-ISO-1", balance=5000)),
                client.post("/decide", json=_make_start("S-ISO-2", balance=12000)),
            )

            # Fire 30 simultaneous requests across both sessions (seqs 2..16 each, scrambled order!)
            reqs_s1 = [client.post("/decide", json=_make_bill("S-ISO-1", seq, 1000)) for seq in reversed(range(2, 17))]
            reqs_s2 = [client.post("/decide", json=_make_bill("S-ISO-2", seq, 1000)) for seq in reversed(range(2, 17))]
            all_resps = await asyncio.gather(*(reqs_s1 + reqs_s2))

            resps_s1 = list(reversed(all_resps[:15]))
            resps_s2 = list(reversed(all_resps[15:]))

            # S-ISO-1 had 5000 -> first 5 approved (seqs 2..6), remaining 10 declined INSUFFICIENT_FUNDS
            for idx, r in enumerate(resps_s1):
                assert r.status_code == 200
                body = r.json()
                if idx < 5:
                    assert body["decision"] == "APPROVE"
                    assert body["balance_after"] == 5000 - (idx + 1) * 1000
                else:
                    assert body["decision"] == "DECLINE"
                    assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"]
                    assert body["balance_after"] == 0

            # S-ISO-2 had 12000 -> first 12 approved (seqs 2..13), remaining 3 declined INSUFFICIENT_FUNDS
            for idx, r in enumerate(resps_s2):
                assert r.status_code == 200
                body = r.json()
                if idx < 12:
                    assert body["decision"] == "APPROVE"
                    assert body["balance_after"] == 12000 - (idx + 1) * 1000
                else:
                    assert body["decision"] == "DECLINE"
                    assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"]
                    assert body["balance_after"] == 0

    asyncio.run(_run())
