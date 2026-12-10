"""Data models for compiled rules and rulesets."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Union


@dataclass(frozen=True)
class FactCondition:
    """Leaf condition comparing a fact with a value using an operator."""

    fact: str
    op: str
    value: Any = None


@dataclass(frozen=True)
class AllCondition:
    """Conjunction of child conditions; empty list is True."""

    children: tuple[Condition, ...]


@dataclass(frozen=True)
class AnyCondition:
    """Disjunction of child conditions; empty list is False."""

    children: tuple[Condition, ...]


@dataclass(frozen=True)
class NotCondition:
    """Logical negation of a child condition."""

    child: Condition


Condition = Union[FactCondition, AllCondition, AnyCondition, NotCondition]


@dataclass(frozen=True)
class CompiledRule:
    """Single compiled rule ready for deterministic evaluation."""

    id: str
    priority: int
    enabled: bool
    when: Condition
    decision: str
    reason: str
    freeze: bool
    stop: bool
    referenced_facts: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class CompiledRuleset:
    """Complete compiled ruleset sorted in official evaluation order."""

    version: str
    default_decision: str
    default_reason: str
    rules: tuple[CompiledRule, ...]  # Already filtered to enabled and sorted by (priority, id)
    all_referenced_facts: frozenset[str] = field(default_factory=frozenset)
