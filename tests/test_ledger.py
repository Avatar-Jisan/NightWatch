"""Financial ledger, internal transfers, freezes, analyst verdicts, and hold capacity tests."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.main import create_app


def _cust(cid: str = "C-1") -> dict[str, Any]:
    return {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 500,
        "last_active_days": 1,
        "avg_monthly_out": 20000,
        "home_geo": "Dhaka",
    }


def _ev(session_id: str, seq: int, ev_type: str, ts: str, **kwargs: Any) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "seq": seq,
        "type": ev_type,
        "ts": ts,
        "received_at": ts,
        **kwargs,
    }


def test_ledger_internal_transfers_verdicts_freeze_and_capacity() -> None:
    async def _run() -> None:
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            sid = "S-LED"
            start = _ev(
                sid,
                1,
                "SESSION_START",
                "2026-12-10T22:00:00+06:00",
                config={
                    "night_start": "2026-12-10T22:00:00+06:00",
                    "night_end": "2026-12-11T04:00:00+06:00",
                    "hold_capacity_per_hour": 2,
                    "gap_timeout_ms": 200,
                    "accounts": [
                        {"account_id": "A-1", "customer_id": "C-1", "balance": 10000},
                        {"account_id": "A-2", "customer_id": "C-2", "balance": 5000},
                    ],
                    "rules": {
                        "version": "R-1",
                        "default": {"decision": "APPROVE", "reason": "NONE"},
                        "rules": [
                            {
                                "id": "R-FREEZE",
                                "priority": 5,
                                "enabled": True,
                                "text": "If the amount is 9000 or more, then decline it as mule activity and freeze the account, and don't check any further rules.",
                            },
                            {
                                "id": "R-HOLD",
                                "priority": 10,
                                "enabled": True,
                                "text": "If the amount is 2000 or more, then hold it for the analysts as card testing, and keep checking the rest.",
                            },
                            {
                                "id": "R-CF",
                                "priority": 15,
                                "enabled": True,
                                "text": "If the bank's analysts have confirmed this payee as a fraudster, decline it as mule activity, and don't check any further rules.",
                            },
                        ],
                    },
                },
            )
            assert (await client.post("/decide", json=start)).status_code == 200

            # seq 2: Approved INTERNAL transfer A-1 -> A-2 for 1000 -> A-1: 9000, A-2: 6000 immediately
            r2 = (
                await client.post(
                    "/decide",
                    json=_ev(
                        sid,
                        2,
                        "TRANSFER",
                        "2026-12-10T22:01:00+06:00",
                        customer=_cust("C-1"),
                        account_id="A-1",
                        amount=1000,
                        rail="INTERNAL",
                        device_id="D-1",
                        geo="Dhaka",
                        counterparty={
                            "account_id": "A-2",
                            "bank": "Byte City Bank",
                            "name": "Alice",
                            "first_seen": None,
                        },
                    ),
                )
            ).json()
            assert r2["decision"] == "APPROVE"
            assert r2["balance_after"] == 9000

            # Verify A-2 received the 1000 immediately (balance 6000; 7000 would be INSUFFICIENT_FUNDS)
            r3 = (
                await client.post(
                    "/decide",
                    json=_ev(
                        sid,
                        3,
                        "BILL_PAY",
                        "2026-12-10T22:02:00+06:00",
                        customer=_cust("C-2"),
                        account_id="A-2",
                        amount=6500,
                        biller_category="GAS",
                    ),
                )
            ).json()
            assert r3["decision"] == "DECLINE"
            assert r3["reason_codes"] == ["INSUFFICIENT_FUNDS"]
            assert r3["balance_after"] == 6000

            # seq 4: Held INTERNAL transfer A-1 -> A-2 for 3000 (uses hold slot 1/2 in hour 22)
            # A-1 drops to 6000, A-2 MUST NOT receive 3000 yet!
            r4 = (
                await client.post(
                    "/decide",
                    json=_ev(
                        sid,
                        4,
                        "TRANSFER",
                        "2026-12-10T22:03:00+06:00",
                        customer=_cust("C-1"),
                        account_id="A-1",
                        amount=3000,
                        rail="INTERNAL",
                        device_id="D-1",
                        geo="Dhaka",
                        counterparty={
                            "account_id": "A-2",
                            "bank": "Byte City Bank",
                            "name": "Alice",
                            "first_seen": None,
                        },
                    ),
                )
            ).json()
            assert r4["decision"] == "HOLD"
            assert r4["balance_after"] == 6000

            # seq 5: Held external transfer A-1 -> X-BAD for 2000 (uses hold slot 2/2 in hour 22) -> A-1: 4000
            r5 = (
                await client.post(
                    "/decide",
                    json=_ev(
                        sid,
                        5,
                        "TRANSFER",
                        "2026-12-10T22:04:00+06:00",
                        customer=_cust("C-1"),
                        account_id="A-1",
                        amount=2000,
                        rail="NPSB",
                        device_id="D-1",
                        geo="Dhaka",
                        counterparty={
                            "account_id": "X-BAD",
                            "bank": "Other",
                            "name": "Bad",
                            "first_seen": None,
                        },
                    ),
                )
            ).json()
            assert r5["decision"] == "HOLD"
            assert r5["balance_after"] == 4000

            # seq 6: Verdict LEGIT on seq 4 -> A-2 is credited 3000 (becomes 9000); capacity does NOT come back!
            assert (
                await client.post(
                    "/decide",
                    json=_ev(sid, 6, "ANALYST_VERDICT", "2026-12-10T22:05:00+06:00", ref_seq=4, verdict="LEGIT"),
                )
            ).status_code == 200

            # seq 7: Verdict FRAUD on seq 5 -> releases 2000 back to A-1 (becomes 6000) & confirms X-BAD!
            assert (
                await client.post(
                    "/decide",
                    json=_ev(sid, 7, "ANALYST_VERDICT", "2026-12-10T22:06:00+06:00", ref_seq=5, verdict="FRAUD"),
                )
            ).status_code == 200

            # seq 8: Repeated FRAUD verdict on seq 5 -> no extra money effect!
            assert (
                await client.post(
                    "/decide",
                    json=_ev(sid, 8, "ANALYST_VERDICT", "2026-12-10T22:07:00+06:00", ref_seq=5, verdict="FRAUD"),
                )
            ).status_code == 200

            # seq 9: Another BILL_PAY >= 2000 in hour 22 on A-1 -> capacity exhausted -> HOLD_CAPACITY_EXCEEDED -> APPROVE!
            r9 = (
                await client.post(
                    "/decide",
                    json=_ev(
                        sid,
                        9,
                        "BILL_PAY",
                        "2026-12-10T22:08:00+06:00",
                        customer=_cust("C-1"),
                        account_id="A-1",
                        amount=2000,
                        biller_category="WATER",
                    ),
                )
            ).json()
            assert r9["decision"] == "APPROVE"
            assert r9["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
            assert r9["matched_rules"] == ["R-HOLD"]
            assert r9["balance_after"] == 4000  # 6000 - 2000

            # seq 10: Transfer to X-BAD -> counterparty.confirmed_fraud is True -> DECLINE (even though amount < 2000)
            r10 = (
                await client.post(
                    "/decide",
                    json=_ev(
                        sid,
                        10,
                        "TRANSFER",
                        "2026-12-10T22:09:00+06:00",
                        customer=_cust("C-1"),
                        account_id="A-1",
                        amount=500,
                        rail="NPSB",
                        device_id="D-1",
                        geo="Dhaka",
                        counterparty={
                            "account_id": "X-BAD",
                            "bank": "Other",
                            "name": "Bad",
                            "first_seen": None,
                        },
                    ),
                )
            ).json()
            assert r10["decision"] == "DECLINE"
            assert r10["matched_rules"] == ["R-CF"]
            assert r10["facts"]["counterparty.confirmed_fraud"] is True
            assert r10["balance_after"] == 4000

            # seq 11: In hour 23 (new hour capacity!), A-2 has 9000 -> BILL_PAY 9000 triggers R-FREEZE -> FREEZE!
            r11 = (
                await client.post(
                    "/decide",
                    json=_ev(
                        sid,
                        11,
                        "BILL_PAY",
                        "2026-12-10T23:01:00+06:00",
                        customer=_cust("C-2"),
                        account_id="A-2",
                        amount=9000,
                        biller_category="INTERNET",
                    ),
                )
            ).json()
            assert r11["decision"] == "DECLINE"
            assert r11["actions"] == [{"type": "FREEZE", "account_id": "A-2"}]
            assert r11["balance_after"] == 9000

            # seq 12: Money-in SALARY_CREDIT still credits frozen A-2!
            r12 = (
                await client.post(
                    "/decide",
                    json=_ev(
                        sid,
                        12,
                        "SALARY_CREDIT",
                        "2026-12-10T23:02:00+06:00",
                        customer=_cust("C-2"),
                        account_id="A-2",
                        amount=1000,
                        source="Acme Corp",
                    ),
                )
            ).json()
            assert r12["decision"] == "APPROVE"
            assert r12["balance_after"] == 10000

            # seq 13: Later money-out on frozen A-2 -> step 2 ACCOUNT_FROZEN!
            r13 = (
                await client.post(
                    "/decide",
                    json=_ev(
                        sid,
                        13,
                        "BILL_PAY",
                        "2026-12-10T23:03:00+06:00",
                        customer=_cust("C-2"),
                        account_id="A-2",
                        amount=100,
                        biller_category="GAS",
                    ),
                )
            ).json()
            assert r13["decision"] == "DECLINE"
            assert r13["reason_codes"] == ["ACCOUNT_FROZEN"]
            assert r13["matched_rules"] == []
            assert r13["balance_after"] == 10000

    asyncio.run(_run())
