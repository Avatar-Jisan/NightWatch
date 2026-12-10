"""Night 0 wave-aware automated test runner against problem_set/Night_Watch_Night_0.json."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.main import create_app

NIGHT0_PATH = Path(__file__).resolve().parent.parent / "problem_set" / "Night_Watch_Night_0.json"


def _assert_response_matches(seq: int, expected_status: int, expected_body: dict[str, Any], actual: httpx.Response) -> None:
    assert actual.status_code == expected_status, (
        f"seq={seq}: expected HTTP {expected_status}, got {actual.status_code} ({actual.text})"
    )
    actual_body = actual.json()

    for key, exp_val in expected_body.items():
        if key == "explanation":
            assert isinstance(actual_body.get("explanation"), str) and actual_body["explanation"], (
                f"seq={seq}: missing or empty explanation"
            )
            continue
        assert key in actual_body, f"seq={seq}: missing key {key!r} in {actual_body}"
        assert actual_body[key] == exp_val, (
            f"seq={seq} field {key!r}: expected {exp_val!r}, got {actual_body[key]!r}"
        )


def test_night0_full_replay() -> None:
    async def _run() -> None:
        fixture = json.loads(NIGHT0_PATH.read_text(encoding="utf-8"))
        deliveries = fixture["deliveries"]
        waves = fixture.get("waves", [])

        app = create_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            health = await client.get("/health")
            assert health.status_code == 200
            assert health.json() == {"status": "ok"}

            i = 0
            n = len(deliveries)
            while i < n:
                d = deliveries[i]
                if d.get("wave") == "ooo":
                    block_idx = d["block"]
                    block_items: list[dict[str, Any]] = []
                    while i < n and deliveries[i].get("wave") == "ooo" and deliveries[i].get("block") == block_idx:
                        block_items.append(deliveries[i])
                        i += 1

                    # Order deliveries according to waves[block_idx]["order"]
                    by_seq = {item["event"]["seq"]: item for item in block_items}
                    order = waves[block_idx]["order"]
                    ordered_items = [by_seq[s] for s in order]

                    async def _send_staggered(item: dict[str, Any], delay_s: float) -> tuple[dict[str, Any], httpx.Response]:
                        if delay_s > 0:
                            await asyncio.sleep(delay_s)
                        resp = await client.post("/decide", json=item["event"])
                        return item, resp

                    results = await asyncio.gather(
                        *[_send_staggered(item, idx * 0.03) for idx, item in enumerate(ordered_items)]
                    )
                    for item, resp in results:
                        _assert_response_matches(
                            item["event"]["seq"], item["status"], item["body"], resp
                        )
                else:
                    resp = await client.post("/decide", json=d["event"])
                    _assert_response_matches(d["event"]["seq"], d["status"], d["body"], resp)
                    i += 1

            # Verify duplicate delivery of seq 6 after RULES_UPDATE/SESSION_END returns exact original response.
            seq6_delivery = next(d for d in deliveries if d["event"]["seq"] == 6)
            dup_resp = await client.post("/decide", json=seq6_delivery["event"])
            _assert_response_matches(6, seq6_delivery["status"], seq6_delivery["body"], dup_resp)

    asyncio.run(_run())
