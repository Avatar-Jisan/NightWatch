"""API-level tests for /health, /decide, extra fields, and 422 compilation failures."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.main import create_app


def _session_start(
    session_id: str = "S-API-1",
    rules: list[dict[str, Any]] | None = None,
    default: dict[str, str] | None = None,
) -> dict[str, Any]:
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
            "gap_timeout_ms": 200,
            "accounts": [
                {"account_id": "A-1", "customer_id": "C-1", "balance": 50000},
            ],
            "rules": {
                "version": "R-1",
                "default": default or {"decision": "APPROVE", "reason": "NONE"},
                "rules": rules if rules is not None else [],
            },
        },
    }


def _bill_pay(session_id: str, seq: int, amount: int = 1000) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "BILL_PAY",
        "ts": f"2026-12-10T22:{seq:02d}:00+06:00",
        "received_at": f"2026-12-10T22:{seq:02d}:01+06:00",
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


def test_health_and_extra_fields_ignored() -> None:
    async def _run() -> None:
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r = await client.get("/health")
            assert r.status_code == 200
            assert r.json() == {"status": "ok"}

            start = _session_start()
            start["unexpected_metadata"] = {"note": "ignore me"}
            r = await client.post("/decide", json=start)
            assert r.status_code == 200
            assert r.json() == {
                "decision": "ACK",
                "reason_codes": ["NONE"],
                "matched_rules": [],
                "actions": [],
            }

            bp = _bill_pay("S-API-1", 2, 500)
            bp["extra_field"] = 999
            r = await client.post("/decide", json=bp)
            assert r.status_code == 200
            body = r.json()
            assert body["decision"] == "APPROVE"
            assert body["balance_after"] == 49500

    asyncio.run(_run())


def test_compilation_failed_session_start_and_rules_update() -> None:
    async def _run() -> None:
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # 1. Failed SESSION_START -> 422, takes seq 1, session exists with default
            bad_start = _session_start(
                session_id="S-422-1",
                rules=[{"id": "R-BAD", "priority": 1, "enabled": True, "text": "gibberish text without outcome"}],
                default={"decision": "HOLD", "reason": "CARD_TESTING"},
            )
            r1 = await client.post("/decide", json=bad_start)
            assert r1.status_code == 422
            assert r1.json() == {"error": "COMPILATION_FAILED"}

            # Duplicate of failed SESSION_START returns same 422
            r1_dup = await client.post("/decide", json=bad_start)
            assert r1_dup.status_code == 422
            assert r1_dup.json() == {"error": "COMPILATION_FAILED"}

            # Next event uses default (HOLD, CARD_TESTING)
            r2 = await client.post("/decide", json=_bill_pay("S-422-1", 2, 2000))
            assert r2.status_code == 200
            assert r2.json()["decision"] == "HOLD"
            assert r2.json()["reason_codes"] == ["CARD_TESTING"]
            assert r2.json()["balance_after"] == 48000

            # 2. Valid SESSION_START with rule, then failed RULES_UPDATE keeps old ruleset
            good_start = _session_start(
                session_id="S-422-2",
                rules=[
                    {
                        "id": "R-1",
                        "priority": 10,
                        "enabled": True,
                        "text": "If the amount is 1000 Taka or more, then decline it as card testing, and don't check any further rules.",
                    }
                ],
            )
            assert (await client.post("/decide", json=good_start)).status_code == 200

            bad_update = {
                "session_id": "S-422-2",
                "seq": 2,
                "type": "RULES_UPDATE",
                "ts": "2026-12-10T22:01:00+06:00",
                "received_at": "2026-12-10T22:01:01+06:00",
                "rules": {
                    "version": "R-BAD",
                    "default": {"decision": "APPROVE", "reason": "NONE"},
                    "rules": [{"id": "R-X", "priority": 1, "enabled": True, "text": "unparseable rule"}],
                },
            }
            ru = await client.post("/decide", json=bad_update)
            assert ru.status_code == 422
            assert ru.json() == {"error": "COMPILATION_FAILED"}

            # Duplicate returns same 422
            ru_dup = await client.post("/decide", json=bad_update)
            assert ru_dup.status_code == 422
            assert ru_dup.json() == {"error": "COMPILATION_FAILED"}

            # seq 3 uses previous active ruleset R-1 -> DECLINE
            r3 = await client.post("/decide", json=_bill_pay("S-422-2", 3, 1500))
            assert r3.status_code == 200
            assert r3.json()["decision"] == "DECLINE"
            assert r3.json()["matched_rules"] == ["R-1"]

    asyncio.run(_run())
