"""Validation and error handling tests for all 400 error codes."""

from __future__ import annotations

import asyncio
import copy
from typing import Any

import httpx

from app.main import create_app


def _valid_start(session_id: str = "S-VAL") -> dict[str, Any]:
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
                {"account_id": "A-1", "customer_id": "C-1", "balance": 10000},
            ],
            "rules": {
                "version": "R-1",
                "default": {"decision": "APPROVE", "reason": "NONE"},
                "rules": [],
            },
        },
    }


def _valid_transfer(seq: int = 2) -> dict[str, Any]:
    return {
        "session_id": "S-VAL",
        "seq": seq,
        "type": "TRANSFER",
        "ts": "2026-12-10T22:05:00+06:00",
        "received_at": "2026-12-10T22:05:01+06:00",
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
        "amount": 500,
        "rail": "NPSB",
        "device_id": "D-1",
        "geo": "Dhaka",
        "counterparty": {
            "account_id": "X-99",
            "bank": "City Bank",
            "name": "Test Payee",
            "first_seen": None,
        },
        "memo": None,
    }


def test_all_validation_errors_and_no_seq_consumption() -> None:
    async def _run() -> None:
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            assert (await client.post("/decide", json=_valid_start())).status_code == 200

            # MALFORMED_JSON
            for raw in (b"", b"{bad json", b"[1,2,3]", b"123", b'"hello"', b'{"a": NaN}'):
                r = await client.post("/decide", content=raw, headers={"content-type": "application/json"})
                assert r.status_code == 400
                assert r.json() == {"error": "MALFORMED_JSON"}

            # UNKNOWN_TYPE
            bad_type = _valid_transfer(2)
            bad_type["type"] = "CRYPTO_WITHDRAW"
            r = await client.post("/decide", json=bad_type)
            assert r.status_code == 400
            assert r.json() == {"error": "UNKNOWN_TYPE"}

            # UNKNOWN_SESSION
            bad_sess = _valid_transfer(2)
            bad_sess["session_id"] = "S-DOES-NOT-EXIST"
            r = await client.post("/decide", json=bad_sess)
            assert r.status_code == 400
            assert r.json() == {"error": "UNKNOWN_SESSION"}

            # MISSING_FIELD (absent and null)
            missing_amt = _valid_transfer(2)
            del missing_amt["amount"]
            assert (await client.post("/decide", json=missing_amt)).json() == {"error": "MISSING_FIELD"}

            null_amt = _valid_transfer(2)
            null_amt["amount"] = None
            assert (await client.post("/decide", json=null_amt)).json() == {"error": "MISSING_FIELD"}

            missing_fs_key = _valid_transfer(2)
            del missing_fs_key["counterparty"]["first_seen"]
            assert (await client.post("/decide", json=missing_fs_key)).json() == {"error": "MISSING_FIELD"}

            # INVALID_FIELD cases
            invalid_cases: list[dict[str, Any]] = []

            c1 = _valid_transfer(2)
            c1["amount"] = 0
            invalid_cases.append(c1)

            c2 = _valid_transfer(2)
            c2["amount"] = -10
            invalid_cases.append(c2)

            c3 = _valid_transfer(2)
            c3["amount"] = True  # bool must not be accepted as int!
            invalid_cases.append(c3)

            c4 = _valid_transfer(2)
            c4["amount"] = 10.5
            invalid_cases.append(c4)

            c5 = _valid_transfer(2)
            c5["rail"] = "SWIFT"
            invalid_cases.append(c5)

            c6 = _valid_transfer(2)
            c6["ts"] = "not-a-timestamp"
            invalid_cases.append(c6)

            c7 = _valid_transfer(2)
            c7["counterparty"]["first_seen"] = "2026-99-99"
            invalid_cases.append(c7)

            c8 = _valid_transfer(2)
            c8["customer"]["segment"] = "VIP"
            invalid_cases.append(c8)

            for bad in invalid_cases:
                resp = await client.post("/decide", json=bad)
                assert resp.status_code == 400
                assert resp.json() == {"error": "INVALID_FIELD"}

            # UNKNOWN_ACCOUNT (sender)
            bad_acc = _valid_transfer(2)
            bad_acc["account_id"] = "A-999"
            resp = await client.post("/decide", json=bad_acc)
            assert resp.status_code == 400
            assert resp.json() == {"error": "UNKNOWN_ACCOUNT"}

            # UNKNOWN_ACCOUNT (INTERNAL recipient)
            bad_int = _valid_transfer(2)
            bad_int["rail"] = "INTERNAL"
            bad_int["counterparty"]["account_id"] = "A-999"
            resp = await client.post("/decide", json=bad_int)
            assert resp.status_code == 400
            assert resp.json() == {"error": "UNKNOWN_ACCOUNT"}

            # Crucial: None of the 400 errors consumed seq 2! Now a valid seq=2 succeeds.
            ok_resp = await client.post("/decide", json=_valid_transfer(2))
            assert ok_resp.status_code == 200
            assert ok_resp.json()["decision"] == "APPROVE"
            assert ok_resp.json()["balance_after"] == 9500

    asyncio.run(_run())
