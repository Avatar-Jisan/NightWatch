"""Ruleset compiler: parses enabled English rules, extracts fact dependencies, and sorts rules."""

from __future__ import annotations

from typing import Any

from app.engine.rule_parser import REPORTABLE_FACTS, parse_rule_text
from app.models.compiled_rule import (
    AllCondition,
    AnyCondition,
    CompiledRule,
    CompiledRuleset,
    Condition,
    FactCondition,
    NotCondition,
)


def _collect_facts(cond: Condition, out: set[str]) -> None:
    if isinstance(cond, FactCondition):
        if cond.fact in REPORTABLE_FACTS:
            out.add(cond.fact)
    elif isinstance(cond, (AllCondition, AnyCondition)):
        for child in cond.children:
            _collect_facts(child, out)
    elif isinstance(cond, NotCondition):
        _collect_facts(cond.child, out)


def compile_ruleset(ruleset_obj: dict[str, Any]) -> CompiledRuleset:
    """Compile a JSON ruleset dict into a sorted, immutable CompiledRuleset.

    Raises CompilationError if any enabled rule fails to parse.
    """
    compiled_rules: list[CompiledRule] = []
    all_facts: set[str] = set()

    for rule_dict in ruleset_obj["rules"]:
        if not rule_dict["enabled"]:
            # Disabled rules are skipped completely (and their facts are never computed).
            continue
        parsed = parse_rule_text(rule_dict["text"])
        rule_facts: set[str] = set()
        _collect_facts(parsed.when, rule_facts)
        all_facts.update(rule_facts)
        compiled_rules.append(
            CompiledRule(
                id=rule_dict["id"],
                priority=rule_dict["priority"],
                enabled=True,
                when=parsed.when,
                decision=parsed.decision,
                reason=parsed.reason,
                freeze=parsed.freeze,
                stop=parsed.stop,
                referenced_facts=frozenset(rule_facts),
            )
        )

    # Sort by lowest priority first, breaking ties by id in ascending code-point order.
    compiled_rules.sort(key=lambda r: (r.priority, r.id))

    default_obj = ruleset_obj["default"]
    return CompiledRuleset(
        version=ruleset_obj["version"],
        default_decision=default_obj["decision"],
        default_reason=default_obj["reason"],
        rules=tuple(compiled_rules),
        all_referenced_facts=frozenset(all_facts),
    )
