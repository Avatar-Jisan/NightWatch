"""Deterministic evaluation of compiled conditions and rulesets."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.engine.operators import eval_operator
from app.models.compiled_rule import (
    AllCondition,
    AnyCondition,
    CompiledRule,
    CompiledRuleset,
    Condition,
    FactCondition,
    NotCondition,
)

_DECISION_RANK = {
    "APPROVE": 1,
    "HOLD": 2,
    "DECLINE": 3,
}


@dataclass(frozen=True)
class EvaluationResult:
    """Combined outcome from evaluating a ruleset on an event."""

    decision: str
    reason_codes: list[str]
    matched_rules: list[str]
    should_freeze: bool


def eval_condition(cond: Condition, fact_lookup: dict[str, Any]) -> bool:
    """Evaluate a Condition AST node to a strict Python bool."""
    if isinstance(cond, FactCondition):
        val = fact_lookup.get(cond.fact)
        return eval_operator(val, cond.op, cond.value)
    if isinstance(cond, AllCondition):
        return all(eval_condition(child, fact_lookup) for child in cond.children)
    if isinstance(cond, AnyCondition):
        return any(eval_condition(child, fact_lookup) for child in cond.children)
    if isinstance(cond, NotCondition):
        return not eval_condition(cond.child, fact_lookup)
    raise TypeError(f"Unknown condition node: {type(cond)!r}")


def evaluate_ruleset(
    ruleset: CompiledRuleset,
    fact_lookup: dict[str, Any],
) -> EvaluationResult:
    """Evaluate enabled rules in priority/id order and combine outcomes."""
    matched_objs: list[CompiledRule] = []
    matched_ids: list[str] = []

    for rule in ruleset.rules:
        if eval_condition(rule.when, fact_lookup):
            matched_objs.append(rule)
            matched_ids.append(rule.id)
            if rule.stop:
                break

    if not matched_objs:
        reason = ruleset.default_reason if ruleset.default_reason else "NONE"
        return EvaluationResult(
            decision=ruleset.default_decision,
            reason_codes=[reason],
            matched_rules=[],
            should_freeze=False,
        )

    best_decision = max(matched_objs, key=lambda r: _DECISION_RANK[r.decision]).decision

    reasons: list[str] = []
    seen_reasons: set[str] = set()
    for rule in matched_objs:
        if rule.reason != "NONE" and rule.reason not in seen_reasons:
            seen_reasons.add(rule.reason)
            reasons.append(rule.reason)
    if not reasons:
        reasons = ["NONE"]

    should_freeze = best_decision == "DECLINE" and any(
        r.decision == "DECLINE" and r.freeze for r in matched_objs
    )

    return EvaluationResult(
        decision=best_decision,
        reason_codes=reasons,
        matched_rules=matched_ids,
        should_freeze=should_freeze,
    )
