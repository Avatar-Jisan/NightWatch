"""Out-of-order sequencing, gap timeout, stale seq, idempotency, and payload mismatch tests."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.main import create_app


def _login(session_id: str, seq: int, minute: int, success: bool = False) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "LOGIN",
        "ts": f"2026-12-10T22:{minute:02d}:00+06:00",
        "received_at": f"2026-12-10T22:{minute:02d}:01+06:00",
        "customer": {
            "id": "C-1",
            "segment": "SALARIED",
            "age_band": "26-35",
            "account_age_days": 100,
            "last_active_days": 1,
            "avg_monthly_out": 10000,
            "home_geo": "Dhaka",
        },
        "device_id": "D-1",
        "geo": "Dhaka",
        "success": success,
    }


def _start(session_id: str, gap_timeout_ms: int = 200) -> dict[str, Any]:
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
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [
                    {
                        "id": "R-FAIL",
                        "priority": 10,
                        "enabled": True,
                        "text": "If the customer has failed to log in 2 or more times in the 30 minutes before this event, hold it for the analysts as an account takeover, and keep checking the rest.",
                    }
                ],
            },
        },
    }


def test_gap_timeout_stale_seq_and_payload_mismatch() -> None:
    async def _run() -> None:
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            sid = "S-SEQ"
            assert (await client.post("/decide", json=_start(sid, gap_timeout_ms=150))).status_code == 200

            # seq 2 is DROPPED! Send seq 3 and seq 4 out of order.
            # After 150ms gap timeout, seq 2 is given up and seq 3 & 4 proceed.
            r3, r4 = await asyncio.gather(
                client.post("/decide", json=_login(sid, 4, 4, success=False)),
                client.post("/decide", json=_login(sid, 3, 3, success=False)),
            )
            assert r3.status_code == 200
            assert r4.status_code == 200

            # Late copy of dropped seq 2 arrives -> 409 STALE_SEQ
            late_2 = await client.post("/decide", json=_login(sid, 2, 2, success=False))
            assert late_2.status_code == 409
            assert late_2.json() == {"error": "STALE_SEQ"}

            # Duplicate of seq 3 with same payload -> 200 ACK
            dup_3 = await client.post("/decide", json=_login(sid, 3, 3, success=False))
            assert dup_3.status_code == 200

            # Same seq 3 with different payload -> 409 PAYLOAD_MISMATCH
            mutated_3 = _login(sid, 3, 3, success=True)
            mis_3 = await client.post("/decide", json=mutated_3)
            assert mis_3.status_code == 409
            assert mis_3.json() == {"error": "PAYLOAD_MISMATCH"}

            # Now seq 5 is a BILL_PAY; only 1 failed login (seq 3, seq 4? Wait: seq 3 AND seq 4 are 2 failed logins, seq 2 was dropped!)
            bp = {
                "session_id": sid,
                "seq": 5,
                "type": "BILL_PAY",
                "ts": "2026-12-10T22:10:00+06:00",
                "received_at": "2026-12-10T22:10:01+06:00",
                "customer": _login(sid, 3, 3)["customer"],
                "account_id": "A-1",
                "amount": 500,
                "biller_category": "GAS",
            }
            r5 = await client.post("/decide", json=bp)
            assert r5.status_code == 200
            assert r5.json()["facts"]["f.failed_logins_30m"] == 2
            assert r5.json()["decision"] == "HOLD"

    asyncio.run(_run())


def test_buffered_payload_mismatch_and_concurrent_duplicate() -> None:
    async def _run() -> None:
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            sid = "S-BUF"
            assert (await client.post("/decide", json=_start(sid, gap_timeout_ms=500))).status_code == 200

            # Buffer seq 3 while seq 2 is missing
            ev3 = _login(sid, 3, 3, success=False)
            ev3_diff = _login(sid, 3, 3, success=True)

            async def _send_3_then_mismatch() -> tuple[httpx.Response, httpx.Response, httpx.Response]:
                t1 = asyncio.create_task(client.post("/decide", json=ev3))
                await asyncio.sleep(0.02)
                # Duplicate while buffered -> waits and gets 200
                t_dup = asyncio.create_task(client.post("/decide", json=ev3))
                # Mismatch while buffered -> immediate 409 PAYLOAD_MISMATCH
                r_mis = await client.post("/decide", json=ev3_diff)
                await asyncio.sleep(0.02)
                # Now send seq 2 to unblock seq 3
                r2 = await client.post("/decide", json=_login(sid, 2, 2, success=False))
                assert r2.status_code == 200
                return await t1, await t_dup, r_mis

            r_ok, r_dup, r_mis = await _send_3_then_mismatch()
            assert r_ok.status_code == 200
            assert r_dup.status_code == 200
            assert r_mis.status_code == 409
            assert r_mis.json() == {"error": "PAYLOAD_MISMATCH"}

    asyncio.run(_run())
