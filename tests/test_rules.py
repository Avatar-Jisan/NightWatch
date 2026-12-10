"""Rule parser, compiler, operators, evaluation order, and combination tests."""

from __future__ import annotations

from app.engine.operators import eval_operator
from app.engine.rule_compiler import compile_ruleset
from app.engine.rule_evaluator import evaluate_ruleset
from app.engine.rule_parser import parse_rule_text
from app.models.compiled_rule import AllCondition, AnyCondition, FactCondition, NotCondition


def test_operators_strict_types_unicode_and_missing() -> None:
    # Missing & null: every operator except is_missing is False
    for op in ("eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any"):
        assert eval_operator(None, op, 1) is False
        assert eval_operator(None, op, []) is False
    assert eval_operator(None, "is_missing", None) is True
    assert eval_operator("", "is_missing", None) is False

    # Bool != int
    assert eval_operator(True, "eq", 1) is False
    assert eval_operator(True, "neq", 1) is False  # type mismatch -> False!
    assert eval_operator(False, "eq", 0) is False
    assert eval_operator(True, "gt", 0) is False
    assert eval_operator(True, "in", [1, "true"]) is False
    assert eval_operator(True, "not_in", [1, "true"]) is True  # different type never equals fact!
    assert eval_operator(True, "in", [True]) is True

    # Exact string equality (case-sensitive, no trimming)
    assert eval_operator("Cash", "eq", "Cash") is True
    assert eval_operator("Cash", "eq", "cash") is False
    assert eval_operator("Cash ", "eq", "Cash") is False
    assert eval_operator("Cash", "neq", "cash") is True

    # Empty lists
    assert eval_operator("BD", "in", []) is False
    assert eval_operator("BD", "not_in", []) is True
    assert eval_operator("hello", "contains_any", []) is False
    assert eval_operator("hello", "contains_any", [""]) is True

    # Unicode NFC + lowercase + Bangla
    nfc = "\u00e9"       # e-acute precomposed
    nfd = "e\u0301"      # e + combining acute
    assert eval_operator(f"Send {nfd} Taka", "contains_any", [nfc.upper()]) is True
    assert eval_operator("জরুরি টাকা পাঠাও", "contains_any", ["টাকা"]) is True

    # > 32-bit integers
    big = 10**14
    assert eval_operator(big, "gt", 10**13) is True
    assert eval_operator(big, "eq", 10**14) is True


def test_english_parser_all_constructs_and_unknown_facts() -> None:
    # 1. Empty all / empty in / contains_any / not / nested both & either
    r1 = parse_rule_text(
        'If all of an empty list of conditions are met, which is always true, '
        'then approve it with no fraud reason, and keep checking the rest.'
    )
    assert r1.when == AllCondition(())
    assert r1.decision == "APPROVE" and r1.reason == "NONE" and not r1.stop

    r2 = parse_rule_text(
        'Decline it as a social engineering scam and freeze the account when '
        'all of these: the customer is an elderly customer, '
        'the memo contains any of these, ignoring case: "parcel", "urgent", '
        'and it is not the case that both the transaction geo is the customer\'s home geo '
        'and the merchant\'s country is none of these: "BD". '
        "Once that matches, don't check any further rules."
    )
    assert r2.decision == "DECLINE"
    assert r2.reason == "SOCIAL_ENGINEERING_SCAM"
    assert r2.freeze is True
    assert r2.stop is True
    assert isinstance(r2.when, AllCondition) and len(r2.when.children) == 3
    assert r2.when.children[0] == FactCondition("event.customer.segment", "eq", "ELDERLY")
    assert r2.when.children[1] == FactCondition("event.memo", "contains_any", ["parcel", "urgent"])
    assert isinstance(r2.when.children[2], NotCondition)
    inner_all = r2.when.children[2].child
    assert isinstance(inner_all, AllCondition)
    assert inner_all.children[0] == FactCondition("txn.geo_is_home", "eq", True)
    assert inner_all.children[1] == FactCondition("event.merchant.country", "not_in", ["BD"])

    # 2. Card testing with `f.small_card_10m` (whose amount is at most 100) + `at least 3` + aged 60 or more
    r3 = parse_rule_text(
        "If the number of earlier card payments of the same card whose amount is at most 100 "
        "in the 10 minutes before this event is at least 3, and the customer is aged 60 or more, "
        "then hold it for the analysts as card testing, and keep checking the rest."
    )
    assert r3.decision == "HOLD" and r3.reason == "CARD_TESTING" and not r3.stop
    assert r3.when == AllCondition((
        FactCondition("f.small_card_10m", "gte", 3),
        FactCondition("event.customer.age_band", "eq", "60+"),
    ))

    # 3. Unknown fact or unsupported window compiles cleanly and reads missing
    r4 = parse_rule_text(
        "If the customer's risk score is 80 or more, or the customer has failed to log in "
        "3 or more times in the 120 minutes before this event, "
        "then decline it as mule activity, and don't check any further rules."
    )
    assert isinstance(r4.when, AnyCondition)
    assert r4.when.children[0].fact.startswith("__unknown__.")
    assert r4.when.children[1].fact.startswith("__unknown__.")

    # 4. Typed value mismatch ("the number 1", "the string \"7000\"")
    r5 = parse_rule_text(
        'If whether the payee is new equals the number 1, and the amount is the string "7000", '
        'hold it for the analysts as dormant reactivation, and keep checking the rest.'
    )
    assert r5.when == AllCondition((
        FactCondition("counterparty.is_new", "eq", 1),
        FactCondition("event.amount", "eq", "7000"),
    ))
    assert r5.reason == "DORMANT_REACTIVATION"


def test_ruleset_ordering_disabled_stop_and_combination() -> None:
    ruleset = compile_ruleset({
        "version": "R-TEST",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {
                "id": "R-DISABLED",
                "priority": 1,
                "enabled": False,
                "text": "If all of an empty list of conditions are met, which is always true, decline it as mule activity, and don't check any further rules.",
            },
            {
                "id": "R-B",
                "priority": 10,
                "enabled": True,
                "text": "If the amount is 100 or more, decline it as card testing and freeze the account, and keep checking the rest.",
            },
            {
                "id": "R-A",
                "priority": 10,
                "enabled": True,
                "text": "If the amount is 50 or more, hold it for the analysts as an account takeover, and keep checking the rest.",
            },
            {
                "id": "R-C",
                "priority": 20,
                "enabled": True,
                "text": "If the amount is 10 or more, approve it with no fraud reason, and don't check any further rules.",
            },
            {
                "id": "R-D",
                "priority": 30,
                "enabled": True,
                "text": "If the amount is 10 or more, hold it for the analysts as mule activity, and keep checking the rest.",
            },
        ],
    })
    # Ties broken by id ascending: R-A before R-B; R-DISABLED skipped
    assert [r.id for r in ruleset.rules] == ["R-A", "R-B", "R-C", "R-D"]

    res = evaluate_ruleset(ruleset, {"event.amount": 200})
    # R-A (HOLD, ACCOUNT_TAKEOVER), R-B (DECLINE, CARD_TESTING, freeze), R-C (APPROVE, NONE, stop=True)
    # R-D does not run because R-C has stop=True!
    assert res.matched_rules == ["R-A", "R-B", "R-C"]
    # DECLINE > HOLD > APPROVE
    assert res.decision == "DECLINE"
    assert res.reason_codes == ["ACCOUNT_TAKEOVER", "CARD_TESTING"]
    assert res.should_freeze is True


def test_english_parser_edge_cases() -> None:
    r_or_feat = parse_rule_text(
        "If the memo of the latest earlier transfer or MFS cash-out is missing or null, "
        "and the sum of event.amount over the earlier transfers or logins of the same customer "
        "in the 60 minutes before this event is 50000 or more, "
        "and the number of earlier transfers or MFS cash-outs of the same device whose amount is at least 10000 "
        "in the 60 minutes before this event is 2 or more, "
        "then hold it for the analysts as mule activity, and keep checking the rest."
    )
    assert r_or_feat.when == AllCondition((
        FactCondition("f.last_out_memo", "is_missing", None),
        FactCondition("f.cust_amt_60m", "gte", 50000),
        FactCondition("f.dev_big_60m", "gte", 2),
    ))

    r_neg = parse_rule_text(
        "Decline it as an account takeover when all of these: "
        "the transaction geo is not the customer's home geo, "
        "the payee is not new, "
        "the customer first paid this payee 7 days ago or less, "
        "the amount is 200 percent or more of the customer's average monthly outgoing, "
        "the event type is one of these: TRANSFER, MFS_CASHOUT, "
        "the customer last logged in successfully 10 minutes ago or less, "
        "and the transaction hour is less than 5. "
        "Once that matches, don't check any further rules."
    )
    assert r_neg.when == AllCondition((
        FactCondition("txn.geo_is_home", "eq", False),
        FactCondition("counterparty.is_new", "eq", False),
        FactCondition("counterparty.first_seen_days", "lte", 7),
        FactCondition("txn.amount_pct_of_monthly_avg", "gte", 200),
        FactCondition("event.type", "in", ["TRANSFER", "MFS_CASHOUT"]),
        FactCondition("f.mins_since_login", "lte", 10),
        FactCondition("txn.hour", "lt", 5),
    ))
