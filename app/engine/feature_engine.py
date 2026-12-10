"""Feature computation engine implementing all 39 feature templates in Rule Language §2."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from app.models.session import HistoryEntry

_MISSING = object()


def get_dotted_field(obj: dict[str, Any], path: str) -> Any:
    """Resolve a dotted field path on an event dict, returning None if absent or null."""
    cur: Any = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _get_key_val(obj: dict[str, Any], key_path: str) -> Any:
    val = get_dotted_field(obj, key_path)
    return _MISSING if val is None else val


def _same_typed_value(a: Any, b: Any) -> bool:
    """Strict equality where values of different JSON types differ."""
    if a is _MISSING or b is _MISSING:
        return False
    if type(a) is bool or type(b) is bool:
        return type(a) is type(b) and a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return type(a) is type(b) and a == b


def _type_key(v: Any) -> tuple[str, Any]:
    """Hashable key distinguishing JSON types (e.g. int 1 vs bool True vs str '1')."""
    if type(v) is bool:
        return ("bool", v)
    if type(v) is int:
        return ("int", v)
    if type(v) is float:
        return ("float", v)
    return (type(v).__name__, v)


EventPredicate = Callable[[dict[str, Any]], bool]


@dataclass(frozen=True)
class FeatureSpec:
    """Declarative specification for one keyword-table feature."""

    kind: str  # 'count', 'sum', 'max', 'distinct', 'latest_field', 'mins_since'
    event_types: frozenset[str]
    key_path: str
    window_mins: int | None = None
    include_current: bool = False
    value_path: str | None = None
    predicate: EventPredicate | None = None


_OUT_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


def _is_failed_login(e: dict[str, Any]) -> bool:
    return type(e.get("success")) is bool and e["success"] is False


def _is_success_login(e: dict[str, Any]) -> bool:
    return type(e.get("success")) is bool and e["success"] is True


def _is_big_amount(e: dict[str, Any]) -> bool:
    amt = e.get("amount")
    return type(amt) is int and amt >= 10000


def _is_small_card(e: dict[str, Any]) -> bool:
    amt = e.get("amount")
    return type(amt) is int and amt <= 100


def _is_new_cp_transfer(e: dict[str, Any]) -> bool:
    cp = e.get("counterparty")
    return isinstance(cp, dict) and cp.get("first_seen") is None


FEATURE_SPECS: dict[str, FeatureSpec] = {
    "f.agents_90m": FeatureSpec(
        kind="distinct",
        event_types=frozenset({"MFS_CASHOUT"}),
        key_path="account_id",
        window_mins=90,
        include_current=True,
        value_path="agent_id",
    ),
    "f.bills_20m": FeatureSpec(
        kind="count",
        event_types=frozenset({"BILL_PAY"}),
        key_path="account_id",
        window_mins=20,
    ),
    "f.card_30m": FeatureSpec(
        kind="count",
        event_types=frozenset({"CARD_TXN"}),
        key_path="card_id",
        window_mins=30,
    ),
    "f.card_cnt_5m": FeatureSpec(
        kind="count",
        event_types=frozenset({"CARD_TXN"}),
        key_path="card_id",
        window_mins=5,
    ),
    "f.card_count_10m": FeatureSpec(
        kind="count",
        event_types=frozenset({"CARD_TXN"}),
        key_path="card_id",
        window_mins=10,
    ),
    "f.card_max_120m": FeatureSpec(
        kind="max",
        event_types=frozenset({"CARD_TXN"}),
        key_path="card_id",
        window_mins=120,
        include_current=True,
        value_path="amount",
    ),
    "f.card_max_30m": FeatureSpec(
        kind="max",
        event_types=frozenset({"CARD_TXN"}),
        key_path="card_id",
        window_mins=30,
        value_path="amount",
    ),
    "f.card_txn_15m": FeatureSpec(
        kind="count",
        event_types=frozenset({"CARD_TXN"}),
        key_path="card_id",
        window_mins=15,
    ),
    "f.cash_count_60m": FeatureSpec(
        kind="count",
        event_types=frozenset({"MFS_CASHOUT"}),
        key_path="customer.id",
        window_mins=60,
    ),
    "f.cash_max_45m": FeatureSpec(
        kind="max",
        event_types=frozenset({"MFS_CASHOUT"}),
        key_path="account_id",
        window_mins=45,
        value_path="amount",
    ),
    "f.cashouts_10m": FeatureSpec(
        kind="count",
        event_types=frozenset({"MFS_CASHOUT"}),
        key_path="account_id",
        window_mins=10,
    ),
    "f.cp_senders_30m": FeatureSpec(
        kind="distinct",
        event_types=frozenset({"TRANSFER"}),
        key_path="counterparty.account_id",
        window_mins=30,
        include_current=True,
        value_path="account_id",
    ),
    "f.cust_amt_60m": FeatureSpec(
        kind="sum",
        event_types=frozenset({"TRANSFER", "LOGIN"}),
        key_path="customer.id",
        window_mins=60,
        value_path="amount",
    ),
    "f.dev_big_60m": FeatureSpec(
        kind="count",
        event_types=frozenset({"TRANSFER", "MFS_CASHOUT"}),
        key_path="device_id",
        window_mins=60,
        predicate=_is_big_amount,
    ),
    "f.dev_fail_30m": FeatureSpec(
        kind="count",
        event_types=frozenset({"LOGIN"}),
        key_path="device_id",
        window_mins=30,
        predicate=_is_failed_login,
    ),
    "f.dev_people_60m": FeatureSpec(
        kind="distinct",
        event_types=frozenset({"LOGIN", "TRANSFER"}),
        key_path="device_id",
        window_mins=60,
        value_path="customer.id",
    ),
    "f.devices_60m": FeatureSpec(
        kind="distinct",
        event_types=frozenset({"LOGIN"}),
        key_path="customer.id",
        window_mins=60,
        value_path="device_id",
    ),
    "f.failed_25m": FeatureSpec(
        kind="count",
        event_types=frozenset({"LOGIN"}),
        key_path="customer.id",
        window_mins=25,
        predicate=_is_failed_login,
    ),
    "f.failed_logins_20m": FeatureSpec(
        kind="count",
        event_types=frozenset({"LOGIN"}),
        key_path="customer.id",
        window_mins=20,
        predicate=_is_failed_login,
    ),
    "f.failed_logins_30m": FeatureSpec(
        kind="count",
        event_types=frozenset({"LOGIN"}),
        key_path="customer.id",
        window_mins=30,
        predicate=_is_failed_login,
    ),
    "f.failed_logins_45m": FeatureSpec(
        kind="count",
        event_types=frozenset({"LOGIN"}),
        key_path="customer.id",
        window_mins=45,
        predicate=_is_failed_login,
    ),
    "f.failed_logins_60m": FeatureSpec(
        kind="count",
        event_types=frozenset({"LOGIN"}),
        key_path="customer.id",
        window_mins=60,
        predicate=_is_failed_login,
    ),
    "f.last_memo": FeatureSpec(
        kind="latest_field",
        event_types=frozenset({"TRANSFER"}),
        key_path="account_id",
        value_path="memo",
    ),
    "f.last_out_memo": FeatureSpec(
        kind="latest_field",
        event_types=frozenset({"TRANSFER", "MFS_CASHOUT"}),
        key_path="account_id",
        value_path="memo",
    ),
    "f.last_reset_method": FeatureSpec(
        kind="latest_field",
        event_types=frozenset({"PASSWORD_RESET"}),
        key_path="customer.id",
        value_path="method",
    ),
    "f.mins_since_device_change": FeatureSpec(
        kind="mins_since",
        event_types=frozenset({"DEVICE_CHANGE"}),
        key_path="customer.id",
    ),
    "f.mins_since_fail": FeatureSpec(
        kind="mins_since",
        event_types=frozenset({"LOGIN"}),
        key_path="customer.id",
        predicate=_is_failed_login,
    ),
    "f.mins_since_login": FeatureSpec(
        kind="mins_since",
        event_types=frozenset({"LOGIN"}),
        key_path="customer.id",
        predicate=_is_success_login,
    ),
    "f.mins_since_out": FeatureSpec(
        kind="mins_since",
        event_types=_OUT_TYPES,
        key_path="account_id",
    ),
    "f.mins_since_reset": FeatureSpec(
        kind="mins_since",
        event_types=frozenset({"PASSWORD_RESET"}),
        key_path="customer.id",
    ),
    "f.mins_since_sim_swap": FeatureSpec(
        kind="mins_since",
        event_types=frozenset({"SIM_SWAP"}),
        key_path="customer.id",
    ),
    "f.new_device": FeatureSpec(
        kind="latest_field",
        event_types=frozenset({"DEVICE_CHANGE"}),
        key_path="customer.id",
        value_path="new_device_id",
    ),
    "f.out_cnt_60m": FeatureSpec(
        kind="count",
        event_types=_OUT_TYPES,
        key_path="account_id",
        window_mins=60,
    ),
    "f.out_count_10m": FeatureSpec(
        kind="count",
        event_types=_OUT_TYPES,
        key_path="account_id",
        window_mins=10,
    ),
    "f.out_count_15m": FeatureSpec(
        kind="count",
        event_types=_OUT_TYPES,
        key_path="account_id",
        window_mins=15,
    ),
    "f.out_count_20m": FeatureSpec(
        kind="count",
        event_types=_OUT_TYPES,
        key_path="account_id",
        window_mins=20,
    ),
    "f.out_count_25m": FeatureSpec(
        kind="count",
        event_types=_OUT_TYPES,
        key_path="account_id",
        window_mins=25,
    ),
    "f.out_count_30m": FeatureSpec(
        kind="count",
        event_types=_OUT_TYPES,
        key_path="account_id",
        window_mins=30,
    ),
    "f.out_new_sum_90m": FeatureSpec(
        kind="sum",
        event_types=frozenset({"TRANSFER"}),
        key_path="account_id",
        window_mins=90,
        value_path="amount",
        predicate=_is_new_cp_transfer,
    ),
    "f.out_sum_30m_inc": FeatureSpec(
        kind="sum",
        event_types=_OUT_TYPES,
        key_path="account_id",
        window_mins=30,
        include_current=True,
        value_path="amount",
    ),
    "f.out_sum_15m": FeatureSpec(
        kind="sum",
        event_types=_OUT_TYPES,
        key_path="account_id",
        window_mins=15,
        value_path="amount",
    ),
    "f.out_sum_30m": FeatureSpec(
        kind="sum",
        event_types=_OUT_TYPES,
        key_path="account_id",
        window_mins=30,
        value_path="amount",
    ),
    "f.out_sum_60m": FeatureSpec(
        kind="sum",
        event_types=_OUT_TYPES,
        key_path="account_id",
        window_mins=60,
        value_path="amount",
    ),
    "f.out_sum_90m": FeatureSpec(
        kind="sum",
        event_types=_OUT_TYPES,
        key_path="account_id",
        window_mins=90,
        value_path="amount",
    ),
    "f.payers_60m": FeatureSpec(
        kind="distinct",
        event_types=frozenset({"TRANSFER"}),
        key_path="counterparty.account_id",
        window_mins=60,
        value_path="account_id",
    ),
    "f.senders_15m": FeatureSpec(
        kind="distinct",
        event_types=frozenset({"TRANSFER"}),
        key_path="counterparty.account_id",
        window_mins=15,
        include_current=True,
        value_path="account_id",
    ),
    "f.senders_to_cp_60m": FeatureSpec(
        kind="distinct",
        event_types=frozenset({"TRANSFER"}),
        key_path="counterparty.account_id",
        window_mins=60,
        include_current=True,
        value_path="account_id",
    ),
    "f.small_card_10m": FeatureSpec(
        kind="count",
        event_types=frozenset({"CARD_TXN"}),
        key_path="card_id",
        window_mins=10,
        predicate=_is_small_card,
    ),
    "f.tr_max_60m": FeatureSpec(
        kind="max",
        event_types=frozenset({"TRANSFER"}),
        key_path="account_id",
        window_mins=60,
        value_path="amount",
    ),
}


def compute_feature(
    name: str,
    history: list[HistoryEntry],
    current_event: dict[str, Any],
    current_ts_epoch: int,
) -> Any:
    """Compute a single keyword-table feature from processed history and current event."""
    spec = FEATURE_SPECS.get(name)
    if spec is None:
        return None

    cur_key = _get_key_val(current_event, spec.key_path)
    if cur_key is _MISSING:
        return None

    # Latest-earlier / minutes-since features scan backwards from newest processed event.
    if spec.kind in ("mins_since", "latest_field"):
        for h in reversed(history):
            if h.type not in spec.event_types:
                continue
            if not _same_typed_value(_get_key_val(h.raw, spec.key_path), cur_key):
                continue
            if spec.predicate is not None and not spec.predicate(h.raw):
                continue
            if spec.kind == "mins_since":
                return (current_ts_epoch - h.ts_epoch_sec) // 60
            # latest_field
            assert spec.value_path is not None
            return get_dotted_field(h.raw, spec.value_path)
        return None

    # Windowed aggregations: [t - W*60, t]
    assert spec.window_mins is not None
    cutoff = current_ts_epoch - spec.window_mins * 60

    def _matches_event(raw: dict[str, Any]) -> bool:
        if raw.get("type") not in spec.event_types:
            return False
        if not _same_typed_value(_get_key_val(raw, spec.key_path), cur_key):
            return False
        if spec.predicate is not None and not spec.predicate(raw):
            return False
        return True

    qualifying: list[dict[str, Any]] = []
    # History is in seq order (strictly increasing ts); scan backwards and break once below cutoff.
    for h in reversed(history):
        if h.ts_epoch_sec < cutoff:
            break
        if h.ts_epoch_sec <= current_ts_epoch and _matches_event(h.raw):
            qualifying.append(h.raw)

    if spec.include_current and _matches_event(current_event):
        qualifying.append(current_event)

    if spec.kind == "count":
        return len(qualifying)

    if spec.kind == "sum":
        assert spec.value_path is not None
        total = 0
        for ev in qualifying:
            v = get_dotted_field(ev, spec.value_path)
            if type(v) is int:
                total += v
        return total

    if spec.kind == "max":
        assert spec.value_path is not None
        best: int | None = None
        for ev in qualifying:
            v = get_dotted_field(ev, spec.value_path)
            if type(v) is int:
                if best is None or v > best:
                    best = v
        return best

    if spec.kind == "distinct":
        assert spec.value_path is not None
        seen: set[tuple[str, Any]] = set()
        for ev in qualifying:
            v = get_dotted_field(ev, spec.value_path)
            if v is not None:
                seen.add(_type_key(v))
        return len(seen)

    return None
