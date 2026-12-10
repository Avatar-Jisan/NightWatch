"""Exhaustive tests for all 39 feature templates and 8 built-in facts in Rule Language §2."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.engine.fact_engine import compute_builtin_fact
from app.engine.feature_engine import FEATURE_SPECS, compute_feature
from app.engine.rule_parser import KNOWN_TABLE_FACTS
from app.models.compiled_rule import CompiledRuleset
from app.models.event import parse_timestamp
from app.models.session import AccountRecord, HistoryEntry, SessionState


def _entry(seq: int, ev_type: str, ts: str, extra: dict[str, Any]) -> HistoryEntry:
    raw = {"seq": seq, "type": ev_type, "ts": ts, **extra}
    dt = parse_timestamp(ts)
    return HistoryEntry(seq=seq, type=ev_type, ts=dt, ts_epoch_sec=int(dt.timestamp()), raw=raw)


def _cust(cid: str = "C-1", avg: int = 10000, home: str = "Dhaka") -> dict[str, Any]:
    return {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 500,
        "last_active_days": 1,
        "avg_monthly_out": avg,
        "home_geo": home,
    }


def test_all_keyword_table_features_registered() -> None:
    builtin = {
        "account.balance",
        "txn.hour",
        "txn.geo_is_home",
        "txn.amount_pct_of_monthly_avg",
        "counterparty.is_new",
        "counterparty.first_seen_days",
        "counterparty.confirmed_fraud",
        "counterparty.mins_since_beneficiary_add",
    }
    assert set(FEATURE_SPECS.keys()) | builtin == KNOWN_TABLE_FACTS


def test_window_boundaries_inclusive_exclusive_and_missing_keys() -> None:
    history = [
        # Exactly 10m before (included)
        _entry(2, "TRANSFER", "2026-12-10T23:00:00+06:00", {"account_id": "A-1", "amount": 1000, "customer": _cust(), "device_id": "D-1", "counterparty": {"account_id": "X-1", "first_seen": None}, "memo": "first"}),
        # 10m01s before (excluded from 10m, included in 15m)
        _entry(1, "BILL_PAY", "2026-12-10T22:59:59+06:00", {"account_id": "A-1", "amount": 500, "customer": _cust()}),
        # Latest transfer has NO memo -> f.last_memo must be None!
        _entry(3, "TRANSFER", "2026-12-10T23:05:00+06:00", {"account_id": "A-1", "amount": 2000, "customer": _cust(), "device_id": "D-1", "counterparty": {"account_id": "X-2", "first_seen": "2026-12-01"}}),
        # MFS cashout at 23:06 with agent AG-1
        _entry(4, "MFS_CASHOUT", "2026-12-10T23:06:00+06:00", {"account_id": "A-1", "amount": 3000, "customer": _cust(), "agent_id": "AG-1", "device_id": "D-1", "memo": "cash"}),
        # Different account A-2
        _entry(5, "TRANSFER", "2026-12-10T23:07:00+06:00", {"account_id": "A-2", "amount": 5000, "customer": _cust("C-2"), "device_id": "D-1", "counterparty": {"account_id": "X-1", "first_seen": None}}),
    ]
    # Reorder history strictly by seq
    history.sort(key=lambda h: h.seq)

    cur_ts = "2026-12-10T23:10:00+06:00"
    cur_epoch = int(parse_timestamp(cur_ts).timestamp())
    cur_mfs = {
        "type": "MFS_CASHOUT",
        "ts": cur_ts,
        "account_id": "A-1",
        "customer": _cust(),
        "amount": 4000,
        "agent_id": "AG-2",
    }

    # f.out_count_10m: excludes seq 1 (22:59:59), includes seq 2 (23:00:00), seq 3, seq 4 -> 3
    assert compute_feature("f.out_count_10m", history, cur_mfs, cur_epoch) == 3
    # f.out_count_15m: includes seq 1..4 -> 4
    assert compute_feature("f.out_count_15m", history, cur_mfs, cur_epoch) == 4
    # f.out_sum_30m (excludes current) vs f.out_sum_30m_inc (includes current)
    assert compute_feature("f.out_sum_30m", history, cur_mfs, cur_epoch) == 6500
    assert compute_feature("f.out_sum_30m_inc", history, cur_mfs, cur_epoch) == 10500
    # f.agents_90m: AG-1 from history + AG-2 from current -> 2
    assert compute_feature("f.agents_90m", history, cur_mfs, cur_epoch) == 2
    # f.last_memo: latest transfer is seq 3 (no memo) -> None (not "first"!)
    assert compute_feature("f.last_memo", history, cur_mfs, cur_epoch) is None
    # f.last_out_memo: latest transfer/mfs is seq 4 ("cash")
    assert compute_feature("f.last_out_memo", history, cur_mfs, cur_epoch) == "cash"
    # Missing key on current event -> None (not 0!)
    assert compute_feature("f.card_count_10m", history, cur_mfs, cur_epoch) is None
    assert compute_feature("f.cp_senders_30m", history, cur_mfs, cur_epoch) is None

    # f.payers_60m vs f.senders_to_cp_60m on TRANSFER to X-1
    cur_tr = {
        "type": "TRANSFER",
        "ts": cur_ts,
        "account_id": "A-3",
        "customer": _cust("C-3"),
        "amount": 1000,
        "counterparty": {"account_id": "X-1", "first_seen": None},
    }
    # Earlier senders to X-1: A-1 (seq 2), A-2 (seq 5) -> 2; inclusive adds A-3 -> 3!
    assert compute_feature("f.payers_60m", history, cur_tr, cur_epoch) == 2
    assert compute_feature("f.senders_to_cp_60m", history, cur_tr, cur_epoch) == 3
    assert compute_feature("f.senders_15m", history, cur_tr, cur_epoch) == 3
    assert compute_feature("f.cp_senders_30m", history, cur_tr, cur_epoch) == 3


def test_card_dev_login_and_distinct_type_sensitivity() -> None:
    history = [
        _entry(1, "LOGIN", "2026-12-10T22:00:00+06:00", {"customer": _cust(), "device_id": "D-1", "success": False}),
        _entry(2, "LOGIN", "2026-12-10T22:05:30+06:00", {"customer": _cust(), "device_id": "D-2", "success": True}),
        _entry(3, "SIM_SWAP", "2026-12-10T22:10:00+06:00", {"customer": _cust()}),
        _entry(4, "DEVICE_CHANGE", "2026-12-10T22:12:00+06:00", {"customer": _cust(), "old_device_id": "D-1", "new_device_id": "D-9"}),
        _entry(5, "PASSWORD_RESET", "2026-12-10T22:14:00+06:00", {"customer": _cust(), "device_id": "D-9", "method": "CALL_CENTER"}),
        _entry(6, "CARD_TXN", "2026-12-10T22:20:00+06:00", {"account_id": "A-1", "customer": _cust(), "card_id": "CARD-1", "amount": 50}),
        _entry(7, "CARD_TXN", "2026-12-10T22:21:00+06:00", {"account_id": "A-1", "customer": _cust(), "card_id": "CARD-1", "amount": 100}),
        _entry(8, "CARD_TXN", "2026-12-10T22:22:00+06:00", {"account_id": "A-1", "customer": _cust(), "card_id": "CARD-1", "amount": 250}),
    ]
    cur_ts = "2026-12-10T22:25:45+06:00"
    cur_epoch = int(parse_timestamp(cur_ts).timestamp())
    cur_card = {
        "type": "CARD_TXN",
        "ts": cur_ts,
        "account_id": "A-1",
        "customer": _cust(),
        "card_id": "CARD-1",
        "amount": 500,
    }
    assert compute_feature("f.small_card_10m", history, cur_card, cur_epoch) == 2
    assert compute_feature("f.card_cnt_5m", history, cur_card, cur_epoch) == 2  # 22:21 and 22:22 >= 22:20:45
    assert compute_feature("f.card_count_10m", history, cur_card, cur_epoch) == 3
    assert compute_feature("f.card_max_30m", history, cur_card, cur_epoch) == 250
    assert compute_feature("f.card_max_120m", history, cur_card, cur_epoch) == 500
    assert compute_feature("f.devices_60m", history, cur_card, cur_epoch) == 2
    assert compute_feature("f.mins_since_fail", history, cur_card, cur_epoch) == 25
    assert compute_feature("f.mins_since_login", history, cur_card, cur_epoch) == 20  # 20m15s rounded down -> 20
    assert compute_feature("f.mins_since_sim_swap", history, cur_card, cur_epoch) == 15
    assert compute_feature("f.mins_since_device_change", history, cur_card, cur_epoch) == 13
    assert compute_feature("f.mins_since_reset", history, cur_card, cur_epoch) == 11
    assert compute_feature("f.new_device", history, cur_card, cur_epoch) == "D-9"
    assert compute_feature("f.last_reset_method", history, cur_card, cur_epoch) == "CALL_CENTER"


def test_builtin_facts_dhaka_calendar_and_beneficiary() -> None:
    ts = parse_timestamp("2026-12-11T01:15:00+06:00")
    ben_ts = parse_timestamp("2026-12-10T23:50:10+06:00")
    session = SessionState(
        session_id="S-B",
        night_start=ts,
        night_end=ts,
        hold_capacity_per_hour=5,
        gap_timeout_ms=1500,
        accounts={"A-1": AccountRecord("A-1", "C-1", 50000, 42000)},
        ruleset=CompiledRuleset("R-1", "APPROVE", "NONE", ()),
        confirmed_fraud_payees={"X-FRAUD"},
        history=[
            HistoryEntry(
                seq=2,
                type="BENEFICIARY_ADD",
                ts=ben_ts,
                ts_epoch_sec=int(ben_ts.timestamp()),
                raw={
                    "type": "BENEFICIARY_ADD",
                    "customer": _cust("C-1"),
                    "beneficiary": {"account_id": "X-FRAUD", "bank": "EBL", "name": "Bad"},
                },
            )
        ],
    )
    tr_event = {
        "type": "TRANSFER",
        "account_id": "A-1",
        "amount": 1500,
        "geo": "Rajshahi",
        "customer": _cust("C-1", avg=0, home="Dhaka"),
        "counterparty": {"account_id": "X-FRAUD", "bank": "EBL", "name": "Bad", "first_seen": "2026-12-09"},
    }
    assert compute_builtin_fact("account.balance", session, tr_event, ts) == 42000
    assert compute_builtin_fact("txn.hour", session, tr_event, ts) == 1
    assert compute_builtin_fact("txn.geo_is_home", session, tr_event, ts) is False
    # avg_monthly_out == 0 -> max(1, 0) == 1 -> 1500 * 100 // 1
    assert compute_builtin_fact("txn.amount_pct_of_monthly_avg", session, tr_event, ts) == 150000
    assert compute_builtin_fact("counterparty.is_new", session, tr_event, ts) is False
    assert compute_builtin_fact("counterparty.first_seen_days", session, tr_event, ts) == 2
    assert compute_builtin_fact("counterparty.confirmed_fraud", session, tr_event, ts) is True
    assert compute_builtin_fact("counterparty.mins_since_beneficiary_add", session, tr_event, ts) == 84

    # CARD_TXN has no geo -> txn.geo_is_home is missing, counterparty.* is missing
    card_ev = {"type": "CARD_TXN", "account_id": "A-1", "amount": 100, "customer": _cust("C-1")}
    assert compute_builtin_fact("txn.geo_is_home", session, card_ev, ts) is None
    assert compute_builtin_fact("counterparty.is_new", session, card_ev, ts) is None
