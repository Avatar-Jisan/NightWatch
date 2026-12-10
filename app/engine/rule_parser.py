"""Deterministic natural-language rule parser following Night Watch Rule Language §1.7 & §2."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.core.exceptions import CompilationError
from app.models.compiled_rule import (
    AllCondition,
    AnyCondition,
    Condition,
    FactCondition,
    NotCondition,
)

# ---------------------------------------------------------------------------
# Keyword Table Canonical Constants
# ---------------------------------------------------------------------------

KNOWN_TABLE_FACTS: frozenset[str] = frozenset({
    # Built-in facts
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
    # Features
    "f.agents_90m",
    "f.bills_20m",
    "f.card_30m",
    "f.card_cnt_5m",
    "f.card_count_10m",
    "f.card_max_120m",
    "f.card_max_30m",
    "f.card_txn_15m",
    "f.cash_count_60m",
    "f.cash_max_45m",
    "f.cashouts_10m",
    "f.cp_senders_30m",
    "f.cust_amt_60m",
    "f.dev_big_60m",
    "f.dev_fail_30m",
    "f.dev_people_60m",
    "f.devices_60m",
    "f.failed_25m",
    "f.failed_logins_20m",
    "f.failed_logins_30m",
    "f.failed_logins_45m",
    "f.failed_logins_60m",
    "f.last_memo",
    "f.last_out_memo",
    "f.last_reset_method",
    "f.mins_since_device_change",
    "f.mins_since_fail",
    "f.mins_since_login",
    "f.mins_since_out",
    "f.mins_since_reset",
    "f.mins_since_sim_swap",
    "f.new_device",
    "f.out_cnt_60m",
    "f.out_count_10m",
    "f.out_count_15m",
    "f.out_count_20m",
    "f.out_count_25m",
    "f.out_count_30m",
    "f.out_new_sum_90m",
    "f.out_sum_30m_inc",
    "f.out_sum_15m",
    "f.out_sum_30m",
    "f.out_sum_60m",
    "f.out_sum_90m",
    "f.payers_60m",
    "f.senders_15m",
    "f.senders_to_cp_60m",
    "f.small_card_10m",
    "f.tr_max_60m",
})

EVENT_FIELDS: frozenset[str] = frozenset({
    "event.type",
    "event.amount",
    "event.account_id",
    "event.customer.id",
    "event.customer.segment",
    "event.customer.age_band",
    "event.customer.account_age_days",
    "event.customer.last_active_days",
    "event.customer.avg_monthly_out",
    "event.customer.home_geo",
    "event.geo",
    "event.device_id",
    "event.rail",
    "event.memo",
    "event.counterparty.account_id",
    "event.counterparty.bank",
    "event.counterparty.name",
    "event.counterparty.first_seen",
    "event.agent_id",
    "event.card_id",
    "event.merchant.id",
    "event.merchant.category",
    "event.merchant.country",
    "event.entry_mode",
    "event.biller_category",
    "event.source",
    "event.source_country",
    "event.success",
    "event.old_device_id",
    "event.new_device_id",
    "event.method",
    "event.beneficiary.account_id",
    "event.beneficiary.bank",
    "event.beneficiary.name",
    "event.ref_seq",
    "event.verdict",
})

# Built-in facts + features that should appear in response `facts` when read by enabled rules.
REPORTABLE_FACTS: frozenset[str] = KNOWN_TABLE_FACTS

_REASON_MAP = [
    (r"\bas\s+(?:an\s+|a\s+)?account\s+takeover\b", "ACCOUNT_TAKEOVER"),
    (r"\bas\s+(?:a\s+)?mule\s+activity\b", "MULE_ACTIVITY"),
    (r"\bas\s+(?:a\s+)?social\s+engineering\s+scam\b", "SOCIAL_ENGINEERING_SCAM"),
    (r"\bas\s+(?:a\s+)?card\s+testing\b", "CARD_TESTING"),
    (r"\bas\s+(?:a\s+)?dormant\s+reactivation\b", "DORMANT_REACTIVATION"),
    (r"\bwith\s+no\s+fraud\s+reason\b", "NONE"),
]

_STR_TOKEN_RE = re.compile(r"\x00STR_(\d+)\x00")
_PAREN_TOKEN_RE = re.compile(r"\x00PAREN_(\d+)\x00")
_LIST_TOKEN_RE = re.compile(r"\x00LIST_(\d+)\x00")

_NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


@dataclass(frozen=True)
class ParsedRule:
    """Intermediate parsed representation of an English rule."""

    when: Condition
    decision: str
    reason: str
    freeze: bool
    stop: bool


class _MaskContext:
    """Stores masked quoted strings, parentheticals, and parsed value lists."""

    def __init__(self) -> None:
        self.strings: list[str] = []
        self.parens: list[str] = []
        self.lists: list[list[Any]] = []

    def add_string(self, s: str) -> str:
        idx = len(self.strings)
        self.strings.append(s)
        return f"\x00STR_{idx}\x00"

    def add_paren(self, s: str) -> str:
        idx = len(self.parens)
        self.parens.append(s)
        return f"\x00PAREN_{idx}\x00"

    def add_list(self, items: list[Any]) -> str:
        idx = len(self.lists)
        self.lists.append(items)
        return f"\x00LIST_{idx}\x00"

    def restore_parens(self, s: str) -> str:
        def repl(m: re.Match[str]) -> str:
            return "(" + self.parens[int(m.group(1))] + ")"
        prev = None
        while prev != s:
            prev = s
            s = _PAREN_TOKEN_RE.sub(repl, s)
        return s

    def restore_strings_raw(self, s: str) -> str:
        return _STR_TOKEN_RE.sub(lambda m: f'"{self.strings[int(m.group(1))]}"', s)


def _mask_strings_and_parens(text: str) -> tuple[str, _MaskContext]:
    ctx = _MaskContext()
    # Normalize curly apostrophes/quotes to ASCII equivalents outside strings first?
    # Careful: inside double-quoted strings, preserve every character verbatim!
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            buf: list[str] = []
            while j < n:
                c = text[j]
                if c == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                elif c == '"':
                    break
                else:
                    buf.append(c)
                    j += 1
            if j >= n:
                raise CompilationError("Unterminated quoted string in rule text")
            out.append(ctx.add_string("".join(buf)))
            i = j + 1
        else:
            if ch in ("’", "‘"):
                out.append("'")
            else:
                out.append(ch)
            i += 1

    masked_str = "".join(out)

    # Mask parentheticals (...) respecting nested parens.
    out2: list[str] = []
    i = 0
    n = len(masked_str)
    while i < n:
        if masked_str[i] == "(":
            depth = 1
            j = i + 1
            while j < n and depth > 0:
                if masked_str[j] == "(":
                    depth += 1
                elif masked_str[j] == ")":
                    depth -= 1
                j += 1
            if depth != 0:
                raise CompilationError("Unbalanced parentheses in rule text")
            inner = masked_str[i + 1 : j - 1]
            out2.append(ctx.add_paren(inner))
            i = j
        else:
            out2.append(masked_str[i])
            i += 1

    return "".join(out2), ctx


def _extract_outcome_and_condition(text: str, ctx: _MaskContext) -> tuple[str, str, bool, bool, str]:
    """Extract (decision, reason, freeze, stop, condition_text) from rule text."""
    # 1. Extract stop clause (always present per §1.7).
    stop: bool | None = None
    stop_patterns = [
        (r"(?:,?\s*(?:and\s+)?|\.\s*(?:once\s+(?:that|it)\s+matches\s*,?\s*)?)(?:don't|do\s+not)\s+check\s+any\s+further\s+rules\.?\s*$", True),
        (r"(?:,?\s*(?:and\s+)?|\.\s*(?:once\s+(?:that|it)\s+matches\s*,?\s*)?)(?:keep|continue)\s+checking\s+the\s+rest\.?\s*$", False),
    ]
    working = text.strip()
    for pat, stop_val in stop_patterns:
        m = re.search(pat, working, flags=re.IGNORECASE)
        if m:
            stop = stop_val
            working = working[: m.start()].strip()
            break

    if stop is None:
        # Also allow stop clause right before a trailing period or mid-sentence.
        if re.search(r"\b(?:don't|do\s+not)\s+check\s+any\s+further\s+rules\b", working, re.IGNORECASE):
            stop = True
            working = re.sub(
                r"(?:,?\s*(?:and\s+)?|\.\s*(?:once\s+(?:that|it)\s+matches\s*,?\s*)?)(?:don't|do\s+not)\s+check\s+any\s+further\s+rules\.?",
                "",
                working,
                flags=re.IGNORECASE,
            ).strip()
        elif re.search(r"\b(?:keep|continue)\s+checking\s+the\s+rest\b", working, re.IGNORECASE):
            stop = False
            working = re.sub(
                r"(?:,?\s*(?:and\s+)?|\.\s*(?:once\s+(?:that|it)\s+matches\s*,?\s*)?)(?:keep|continue)\s+checking\s+the\s+rest\.?",
                "",
                working,
                flags=re.IGNORECASE,
            ).strip()
        else:
            raise CompilationError("Missing stop specification in rule text")

    # 2. Determine whether outcome is at the start or at the end.
    start_outcome_m = re.match(
        r"^(approve|hold|decline)\s+it\b(.*?)\b(?:when|if)\b\s+(.+)$",
        working,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if start_outcome_m:
        outcome_raw = f"{start_outcome_m.group(1)} it {start_outcome_m.group(2)}"
        cond_raw = start_outcome_m.group(3).strip()
    else:
        end_outcome_m = re.search(
            r"(?:,?\s*\bthen\b\s+|,\s+|\.\s+)\b(approve|hold|decline)\s+it\b(.*)$",
            working,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if not end_outcome_m:
            raise CompilationError("Missing outcome decision in rule text")
        outcome_raw = f"{end_outcome_m.group(1)} it {end_outcome_m.group(2)}"
        cond_raw = working[: end_outcome_m.start()].strip()
        cond_raw = re.sub(r"^(?:if|when|whenever)\s+", "", cond_raw, flags=re.IGNORECASE).strip()

    # Restore parens inside outcome_raw (e.g. "hold it (for the analysts)").
    outcome_full = ctx.restore_parens(outcome_raw)

    # Parse decision
    dec_m = re.search(r"\b(approve|hold|decline)\s+it\b", outcome_full, flags=re.IGNORECASE)
    if not dec_m:
        raise CompilationError("Could not parse outcome decision")
    decision = dec_m.group(1).upper()

    # Parse reason
    reason: str | None = None
    for pat, code in _REASON_MAP:
        if re.search(pat, outcome_full, flags=re.IGNORECASE):
            reason = code
            break
    if reason is None:
        raise CompilationError("Could not parse outcome reason")

    # Parse freeze
    freeze = bool(re.search(r"\bfreeze\s+the\s+account\b", outcome_full, flags=re.IGNORECASE))
    if freeze and decision != "DECLINE":
        freeze = False

    cond_raw = cond_raw.rstrip(".,; ").strip()
    if not cond_raw:
        raise CompilationError("Empty condition text")

    return decision, reason, freeze, stop, cond_raw


# ---------------------------------------------------------------------------
# Value & List Parsing
# ---------------------------------------------------------------------------


def _parse_single_literal(token: str, ctx: _MaskContext) -> Any:
    t = token.strip().rstrip(".,;")
    if not t:
        raise CompilationError("Empty literal token")

    # Explicit typed wrappers per §1.7: "the number 1", "the string \"7000\""
    m_num_type = re.match(r"^the\s+number\s+(-?\d+)$", t, re.IGNORECASE)
    if m_num_type:
        return int(m_num_type.group(1))
    m_str_type = re.match(r"^the\s+string\s+\x00STR_(\d+)\x00$", t, re.IGNORECASE)
    if m_str_type:
        return ctx.strings[int(m_str_type.group(1))]

    # Exact string token
    m_str = re.fullmatch(r"\x00STR_(\d+)\x00", t)
    if m_str:
        return ctx.strings[int(m_str.group(1))]

    low = t.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low == "null":
        return None
    if re.fullmatch(r"-?\d+", t):
        return int(t)

    # Enum literals (plain or code)
    enum_val = _match_enum_phrase(t)
    if enum_val is not None:
        return enum_val

    raise CompilationError(f"Unrecognized literal value: {token!r}")


def _match_enum_phrase(phrase: str) -> str | None:
    p = phrase.strip().lower()
    # Rails
    for r in ("npsb", "beftn", "rtgs", "internal"):
        if re.search(rf"\b{r}\b", p):
            return r.upper()
    # Entry mode
    if re.search(r"\bonline\b", p):
        return "ONLINE"
    if re.search(r"\b(?:pos|point\s+of\s+sale)\b", p):
        return "POS"
    # Segments
    if re.search(r"\belderly\b", p):
        return "ELDERLY"
    if re.search(r"\bsalaried\b", p):
        return "SALARIED"
    if re.search(r"\bstudent\b", p):
        return "STUDENT"
    if re.search(r"\bbusiness\b", p):
        return "BUSINESS"
    if re.search(r"\bexpat(?:_|\s+)family\b", p):
        return "EXPAT_FAMILY"
    if re.search(r"\bgeneral\b", p):
        return "GENERAL"
    # Age bands
    for band in ("18-25", "26-35", "36-45", "46-59", "60+"):
        if band in p:
            return band
    if re.search(r"\baged?\s+60\s+or\s+more\b", p):
        return "60+"
    m_age_range = re.search(r"\baged?\s+(18|26|36|46)\s+(?:to|-)\s+(25|35|45|59)\b", p)
    if m_age_range:
        return f"{m_age_range.group(1)}-{m_age_range.group(2)}"
    # Verdicts
    if re.search(r"\bfraud\b", p):
        return "FRAUD"
    if re.search(r"\blegit\b", p):
        return "LEGIT"
    # Event types (exact uppercase or plain English)
    event_map = [
        (r"\b(?:login|LOGIN)\b", "LOGIN"),
        (r"\b(?:device\s+change|DEVICE_CHANGE)\b", "DEVICE_CHANGE"),
        (r"\b(?:sim\s+swap|SIM_SWAP)\b", "SIM_SWAP"),
        (r"\b(?:password\s+reset|PASSWORD_RESET)\b", "PASSWORD_RESET"),
        (r"\b(?:beneficiary\s+add|BENEFICIARY_ADD)\b", "BENEFICIARY_ADD"),
        (r"\b(?:transfer|TRANSFER)\b", "TRANSFER"),
        (r"\b(?:mfs\s+cash-?out|MFS_CASHOUT)\b", "MFS_CASHOUT"),
        (r"\b(?:card\s+payment|CARD_TXN)\b", "CARD_TXN"),
        (r"\b(?:bill\s+payment|BILL_PAY)\b", "BILL_PAY"),
        (r"\b(?:salary\s+credit|SALARY_CREDIT)\b", "SALARY_CREDIT"),
        (r"\b(?:incoming\s+remittance|REMITTANCE_IN)\b", "REMITTANCE_IN"),
        (r"\b(?:analyst\s+verdict|ANALYST_VERDICT)\b", "ANALYST_VERDICT"),
    ]
    for pat, ev in event_map:
        if re.search(pat, phrase, re.IGNORECASE):
            return ev
    return None


def _mask_value_lists_and_boundaries(cond_text: str, ctx: _MaskContext) -> str:
    """Mask list literals (in/not_in/contains_any) and `or` inside numeric boundaries."""
    s = cond_text
    s = re.sub(
        r"(contains\s+any\s+of(?:\s+these)?)\s*,?\s*ignoring\s+case",
        r"\1",
        s,
        flags=re.IGNORECASE,
    )

    # 1. Protect `or` inside numeric boundaries, `missing or null`, and feature event-type lists
    s = re.sub(
        r"(\b-?\d+\s+(?:Taka\s+|minutes\s+(?:ago\s+)?|mins\s+(?:ago\s+)?|times\s+|days\s+(?:ago\s+)?|percent\s+|%\s+|outgoing\s+payments?\s+)?)\bor\b(\s+(?:more|less)\b)",
        lambda m: f"{m.group(1)}\x00OR\x00{m.group(2)}",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r"\bmissing\s+or\s+null\b", "missing \x00OR\x00 null", s, flags=re.IGNORECASE)
    s = re.sub(r"\bnull\s+or\s+missing\b", "null \x00OR\x00 missing", s, flags=re.IGNORECASE)
    s = re.sub(r"\bon\s+top\s+of\s+(?:both|all)\s+of\s+those\s+", "", s, flags=re.IGNORECASE)
    s = re.sub(
        r"\b(transfers?)\s+or\s+(logins?|mfs\s+cash-?outs?)\b",
        lambda m: f"{m.group(1)} \x00OR\x00 {m.group(2)}",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"\b(logins?)\s+or\s+(transfers?)\b",
        lambda m: f"{m.group(1)} \x00OR\x00 {m.group(2)}",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"\b(card\s+payments?,?)\s+or\s+(bill\s+payments?)\b",
        lambda m: f"{m.group(1)} \x00OR\x00 {m.group(2)}",
        s,
        flags=re.IGNORECASE,
    )

    # 2. Mask empty lists explicitly described per §1.7
    s = re.sub(
        r"\b(is\s+(?:one|none)\s+of|contains\s+any\s+of)\s+(?:an\s+empty\s+list(?:\s+of\s+(?:values|strings))?(?:\s*,?\s*which\s+is\s+(?:never|always)\s+(?:true|false))?|the\s+empty\s+list)",
        lambda m: f"{m.group(1)} {ctx.add_list([])}",
        s,
        flags=re.IGNORECASE,
    )

    # 3. Mask non-empty value lists after `is one of`, `is none of`, `contains any of ...`
    list_intro_re = re.compile(
        r"\b(is\s+one\s+of(?:\s+these)?|is\s+none\s+of(?:\s+these)?|contains\s+any\s+of(?:\s+these)?(?:\s*,?\s*ignoring\s+case)?)(?:\s*:\s*|\s+)",
        flags=re.IGNORECASE,
    )
    result_parts: list[str] = []
    pos = 0
    while pos < len(s):
        m = list_intro_re.search(s, pos)
        if not m:
            result_parts.append(s[pos:])
            break
        result_parts.append(s[pos : m.end()])
        rest = s[m.end() :]
        # If already masked as empty list token, skip
        if rest.startswith("\x00LIST_"):
            pos = m.end()
            continue

        # Parse sequence of literal items from `rest`
        items, consumed = _consume_list_items(rest, ctx)
        result_parts.append(ctx.add_list(items))
        pos = m.end() + consumed

    return "".join(result_parts)


def _consume_list_items(rest: str, ctx: _MaskContext) -> tuple[list[Any], int]:
    """Consume comma/and/or-separated literal items from the start of `rest`."""
    item_pat = re.compile(
        r"^(?:"
        r"the\s+number\s+-?\d+\b"
        r"|the\s+string\s+\x00STR_\d+\x00"
        r"|\x00STR_\d+\x00"
        r"|-?\d+\b"
        r"|(?:true|false|null)\b"
        r"|(?:NPSB|BEFTN|RTGS|INTERNAL|ONLINE|POS|FRAUD|LEGIT)\b"
        r"|(?:STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL)\b"
        r"|(?:LOGIN|DEVICE_CHANGE|SIM_SWAP|PASSWORD_RESET|BENEFICIARY_ADD|TRANSFER|MFS_CASHOUT|CARD_TXN|BILL_PAY|SALARY_CREDIT|REMITTANCE_IN|ANALYST_VERDICT)\b"
        r"|18-25\b|26-35\b|36-45\b|46-59\b|60\+"
        r")",
        flags=re.IGNORECASE,
    )
    items: list[Any] = []
    idx = 0
    n = len(rest)

    while idx < n:
        # Skip leading whitespace
        ws_m = re.match(r"^\s*", rest[idx:])
        if ws_m:
            idx += ws_m.end()
        m_item = item_pat.match(rest[idx:])
        if not m_item:
            break
        items.append(_parse_single_literal(m_item.group(0), ctx))
        idx += m_item.end()

        # Look ahead for separator `,` or `or` / `and` ONLY if followed by another literal item!
        sep_m = re.match(r"^(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+)", rest[idx:], flags=re.IGNORECASE)
        if sep_m:
            after_sep = rest[idx + sep_m.end() :]
            if item_pat.match(after_sep):
                idx += sep_m.end()
                continue
        break

    if not items:
        raise CompilationError(f"Expected list values near: {rest[:60]!r}")
    return items, idx


# ---------------------------------------------------------------------------
# Recursive-Descent Condition Tree Parser
# ---------------------------------------------------------------------------


def _split_top_level(text: str, connector: str) -> list[str]:
    """Split `text` on top-level `connector` ('and' or 'or' or 'comma'), respecting `both`/`either`/colon-lists."""
    # Tokenize into words/punctuation while keeping exact character offsets.
    tokens = list(re.finditer(r",|;|[^\s,;]+", text))
    splits: list[tuple[int, int]] = []
    both_depth = 0
    either_depth = 0

    i = 0
    while i < len(tokens):
        tok = tokens[i].group(0)
        low = tok.lower()

        if low == "both":
            both_depth += 1
        elif low == "either":
            either_depth += 1
        elif tok.endswith(":") and i > 0:
            # Colon-list header like `these:` / `together:` extends to end of current group;
            # stop splitting at top-level once inside a colon-list header!
            if i + 1 < len(tokens) and tokens[i + 1].group(0).startswith("\x00LIST_"):
                i += 1
                continue
            if both_depth == 0 and either_depth == 0:
                break
        elif low == "and":
            if both_depth > 0:
                both_depth -= 1
            elif either_depth == 0 and connector == "and":
                # Check if preceded immediately by a comma token
                start_pos = tokens[i - 1].start() if (i > 0 and tokens[i - 1].group(0) == ",") else tokens[i].start()
                splits.append((start_pos, tokens[i].end()))
        elif low == "or":
            if either_depth > 0:
                either_depth -= 1
            elif both_depth == 0 and connector == "or":
                start_pos = tokens[i - 1].start() if (i > 0 and tokens[i - 1].group(0) == ",") else tokens[i].start()
                splits.append((start_pos, tokens[i].end()))
        elif tok in (",", ";") and connector == "list_item" and both_depth == 0 and either_depth == 0:
            # In colon lists, `, and ` or `, or ` or `,` separates items
            comma_start = tokens[i].start()
            end_pos = tokens[i].end()
            if i + 1 < len(tokens) and tokens[i + 1].group(0).lower() in ("and", "or"):
                end_pos = tokens[i + 1].end()
                i += 1
            splits.append((comma_start, end_pos))
        elif low in ("and", "or") and connector == "list_item" and both_depth == 0 and either_depth == 0:
            splits.append((tokens[i].start(), tokens[i].end()))

        i += 1

    if not splits:
        return [text]

    parts: list[str] = []
    prev = 0
    for s_pos, e_pos in splits:
        part = text[prev:s_pos].strip(" ,;")
        if part:
            parts.append(part)
        prev = e_pos
    tail = text[prev:].strip(" ,;")
    if tail:
        parts.append(tail)
    return parts


def _parse_condition(text: str, ctx: _MaskContext) -> Condition:
    s = text.strip(" .;,").strip()
    if not s:
        raise CompilationError("Empty condition")

    # 1. Empty condition lists (§1.7)
    if re.fullmatch(
        r"(?:all\s+of\s+an\s+empty\s+list\s+of\s+conditions(?:\s+are\s+met)?(?:\s*,?\s*which\s+is\s+always\s+true)?|an\s+empty\s+all\s+(?:list|group))",
        s,
        flags=re.IGNORECASE,
    ):
        return AllCondition(())
    if re.fullmatch(
        r"(?:any(?:\s+one)?\s+of\s+an\s+empty\s+list\s+of\s+conditions(?:\s+are\s+met)?(?:\s*,?\s*which\s+is\s+(?:always\s+false|never\s+true))?|an\s+empty\s+any\s+(?:list|group))",
        s,
        flags=re.IGNORECASE,
    ):
        return AnyCondition(())

    # 2. Top-level `and` split (depth-aware)
    and_parts = _split_top_level(s, "and")
    if len(and_parts) > 1:
        return AllCondition(tuple(_parse_condition(p, ctx) for p in and_parts))

    # 3. Top-level `or` split (depth-aware)
    or_parts = _split_top_level(s, "or")
    if len(or_parts) > 1:
        return AnyCondition(tuple(_parse_condition(p, ctx) for p in or_parts))

    # 4. `it is not the case that ...`
    not_m = re.match(r"^it\s+is\s+not\s+the\s+case\s+that\s+(.+)$", s, flags=re.IGNORECASE | re.DOTALL)
    if not_m:
        return NotCondition(_parse_condition(not_m.group(1), ctx))

    # 5. Binary `both ... and ...`
    both_m = re.match(r"^both\s+(.+)$", s, flags=re.IGNORECASE | re.DOTALL)
    if both_m:
        inner_parts = _split_top_level(both_m.group(1), "and")
        if len(inner_parts) >= 2:
            return AllCondition(tuple(_parse_condition(p, ctx) for p in inner_parts))

    # 6. Binary `either ... or ...`
    either_m = re.match(r"^either\s+(.+)$", s, flags=re.IGNORECASE | re.DOTALL)
    if either_m:
        inner_parts = _split_top_level(either_m.group(1), "or")
        if len(inner_parts) >= 2:
            return AnyCondition(tuple(_parse_condition(p, ctx) for p in inner_parts))

    # 7. Colon-list headers for `all` / `any`
    all_list_m = re.match(
        r"^(?:all\s+of\s+(?:these|the\s+following)(?:\s+conditions)?|all\s+of\s+them|(?:two|three|four|five|six|seven|eight|nine|ten|\d+)\s+(?:things|conditions)(?:\s+(?:come\s+together|hold|are\s+true|apply))?|all)\s*:\s*(.+)$",
        s,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if all_list_m:
        items = _split_top_level(all_list_m.group(1), "list_item")
        return AllCondition(tuple(_parse_condition(p, ctx) for p in items))

    any_list_m = re.match(
        r"^(?:any\s+(?:one\s+)?of\s+(?:these|the\s+following)(?:\s+conditions)?|at\s+least\s+one\s+of\s+(?:these|the\s+following)(?:\s+conditions)?|either\s+of\s+these)\s*:\s*(.+)$",
        s,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if any_list_m:
        items = _split_top_level(any_list_m.group(1), "list_item")
        return AnyCondition(tuple(_parse_condition(p, ctx) for p in items))

    # 8. Leaf condition
    return _parse_leaf(s, ctx)


# ---------------------------------------------------------------------------
# Leaf Parser: Fact + Operator + Value
# ---------------------------------------------------------------------------


def _extract_op_and_value(clause: str, ctx: _MaskContext) -> tuple[str, Any, str]:
    """Extract (op, value, subject_text) from a leaf clause, restoring protected tokens."""
    # Restore `\x00OR\x00` inside clause for clean pattern matching.
    c = clause.replace("\x00OR\x00", "or")

    # 1. is_missing
    m = re.search(r"\b(?:is\s+missing(?:\s+or\s+null)?|is\s+null\s+or\s+missing)\s*$", c, re.IGNORECASE)
    if m:
        return "is_missing", None, c[: m.start()].strip()

    # 2. contains_any
    m = re.search(
        r"\bcontains\s+any\s+of(?:\s+these)?(?:\s*,?\s*ignoring\s+case)?\s*:?\s*\x00LIST_(\d+)\x00\s*$",
        c,
        re.IGNORECASE,
    )
    if m:
        vals = ctx.lists[int(m.group(1))]
        return "contains_any", vals, c[: m.start()].strip()

    # 3. not_in
    m = re.search(r"\bis\s+none\s+of(?:\s+these)?\s*:?\s*\x00LIST_(\d+)\x00\s*$", c, re.IGNORECASE)
    if m:
        vals = ctx.lists[int(m.group(1))]
        return "not_in", vals, c[: m.start()].strip()

    # 4. in
    m = re.search(r"\bis\s+one\s+of(?:\s+these)?\s*:?\s*\x00LIST_(\d+)\x00\s*$", c, re.IGNORECASE)
    if m:
        vals = ctx.lists[int(m.group(1))]
        return "in", vals, c[: m.start()].strip()

    # 5. Special case: `age_band` `"aged 60 or more"` / `"aged 18 to 25"` (must precede gte!)
    if (
        re.search(r"\baged?\s+60\s+or\s+more\b", c, re.IGNORECASE)
        and not re.search(r"\bminutes?\b|\bTaka\b|\bis\s+not\b", c, re.IGNORECASE)
    ):
        return "eq", "60+", "event.customer.age_band"
    m_age = re.search(r"\baged?\s+(18|26|36|46)\s+(?:to|-)\s+(25|35|45|59)\b", c, re.IGNORECASE)
    if m_age and not re.search(r"\bis\s+not\b", c, re.IGNORECASE):
        return "eq", f"{m_age.group(1)}-{m_age.group(2)}", "event.customer.age_band"

    # 6. Numeric boundary operators (gte, lte, gt, lt) — handles both suffix ("X or more") and prefix ("at least X")!
    unit_opt = r"(?:\s+(?:Taka|minutes?(?:\s+ago)?|mins?(?:\s+ago)?|times?|days?(?:\s+ago)?|percent|%|outgoing\s+payments?))?"
    # Suffix forms: `50000 Taka or more`, `60 minutes ago or less`
    for pat, op_name in (
        (rf"(-?\d+){unit_opt}\s+or\s+more\b", "gte"),
        (rf"(-?\d+){unit_opt}\s+or\s+less\b", "lte"),
    ):
        matches = list(re.finditer(pat, c, re.IGNORECASE))
        if matches:
            chosen = None
            for cand in reversed(matches):
                before = c[: cand.start()].lower()
                if re.search(r"\b(?:whose|with)\s+(?:an?\s+)?(?:event\.)?amount\s+(?:is\s+|of\s+)?$", before):
                    continue
                chosen = cand
                break
            if chosen is not None:
                subj = (c[: chosen.start()] + " " + c[chosen.end() :]).strip()
                return op_name, int(chosen.group(1)), subj

    # Prefix forms: `at least X`, `no more than X`, `at most X`, `more than X`, `greater than X`, `less than X`, `fewer than X`
    prefix_ops = [
        (r"\bat\s+least\s+(-?\d+)", "gte"),
        (r"\bno\s+more\s+than\s+(-?\d+)", "lte"),
        (r"\bat\s+most\s+(-?\d+)", "lte"),
        (r"\b(?:more|greater)\s+than\s+(-?\d+)", "gt"),
        (r"\b(?:less|fewer)\s+than\s+(-?\d+)", "lt"),
    ]
    for pat, op_name in prefix_ops:
        matches = list(re.finditer(pat, c, re.IGNORECASE))
        if matches:
            chosen = None
            for cand in reversed(matches):
                before = c[: cand.start()].lower()
                if re.search(r"\b(?:whose|with)\s+(?:an?\s+)?(?:event\.)?amount\s+(?:is\s+|of\s+)?$", before):
                    continue
                chosen = cand
                break
            if chosen is not None:
                subj = (c[: chosen.start()] + " " + c[chosen.end() :]).strip()
                return op_name, int(chosen.group(1)), subj

    # 7. neq
    m = re.search(
        r"\b(?:is\s+not\s+equal\s+to|does\s+not\s+equal|is\s+something\s+other\s+than)\s+(.+?)\s*$",
        c,
        re.IGNORECASE,
    )
    if m:
        try:
            val = _parse_single_literal(m.group(1), ctx)
            return "neq", val, c[: m.start()].strip()
        except CompilationError:
            pass
    m = re.search(r"\bis\s+not\s+(.+?)\s*$", c, re.IGNORECASE)
    if m:
        try:
            val = _parse_single_literal(m.group(1), ctx)
            return "neq", val, c[: m.start()].strip()
        except CompilationError:
            pass

    # 8. eq (explicit)
    m = re.search(
        r"\b(?:is\s+equal\s+to|equals|is|was)\s+("
        r"(?:the\s+(?:number|string)\s+)?(?:\x00STR_\d+\x00|-?\d+|true|false|null)"
        r"|NPSB|BEFTN|RTGS|INTERNAL|ONLINE|POS|FRAUD|LEGIT"
        r"|STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL"
        r"|18-25|26-35|36-45|46-59|60\+"
        r"|LOGIN|DEVICE_CHANGE|SIM_SWAP|PASSWORD_RESET|BENEFICIARY_ADD"
        r"|TRANSFER|MFS_CASHOUT|CARD_TXN|BILL_PAY|SALARY_CREDIT|REMITTANCE_IN|ANALYST_VERDICT"
        r")\s*$",
        c,
        re.IGNORECASE,
    )
    if m:
        val = _parse_single_literal(m.group(1), ctx)
        return "eq", val, c[: m.start()].strip()

    # 9. Implicit eq (enums / booleans / event types)
    return "eq_implicit", None, c


def _resolve_feature(text_full: str, low: str) -> str | None:
    """Match natural-language feature descriptions from Rule Language §2."""
    # Extract window N in minutes if mentioned (`in the N minutes before`, `in the last N minutes`, `past N minutes`)
    win_m = re.search(r"\b(?:in\s+the\s+(?:last\s+|past\s+)?|last\s+|past\s+)(\d+)\s+minutes?\b", low)
    if not win_m:
        win_m = re.search(r"\b(\d+)\s+minutes?\s+before\b", low)
    win = int(win_m.group(1)) if win_m else None

    # 1. "minutes since ..." / "... ago" / "latest ..." features
    is_recency_or_history = bool(
        re.search(r"\b(?:minutes?\b|ago\b|latest\b|last\b|earlier\b|previous\b|most\s+recent\b|since\b)", low)
    )
    if re.search(r"\bsim\b.*\bswap(?:ped)?\b|\bsim\s+card\s+(?:was\s+)?replaced\b", low) and is_recency_or_history:
        return "f.mins_since_sim_swap"
    if re.search(r"\bdevice\s+change\b|\bchanged\s+(?:their\s+)?device\b", low) and is_recency_or_history:
        if re.search(r"\bnew\s+device\b", low) and not re.search(r"\bminutes?\b|\bago\b|\bsince\b", low):
            return "f.new_device"
        return "f.mins_since_device_change"
    if re.search(r"\bpassword\b.*\breset\b|\breset\b.*\bpassword\b", low) and is_recency_or_history:
        if re.search(r"\bmethod\b|\bhow\b", low) and re.search(r"\b(?:latest|last|earlier|previous|most\s+recent)\b", low):
            return "f.last_reset_method"
        if re.search(r"\bminutes?\b|\bago\b|\bsince\b|\blast\b|\blatest\b", low) and not re.search(r"\bmethod\b|\bhow\b", low):
            return "f.mins_since_reset"

    # 2. Latest memo features
    if re.search(r"\bmemo\b", low) and re.search(r"\b(?:latest|last|previous|earlier)\b", low):
        if re.search(r"\bmfs\s+cash-?out\b|\boutgoing\b", low):
            return "f.last_out_memo"
        if re.search(r"\btransfer\b", low):
            return "f.last_memo"

    # 3. `mins_since_*` without a window ("minutes since ...") vs windowed counts
    is_minutes_since = bool(re.search(r"\bminutes?\s+since\b|\bminutes?\s+ago\b|\bfull\s+minutes\b", low)) and win is None

    if is_minutes_since:
        if re.search(r"\bfailed\b|\bfail", low) and re.search(r"\blog\s*in|\blogin|\blogged\s*in", low):
            return "f.mins_since_fail"
        if re.search(r"\bsuccessful(?:ly)?\b|\bsucceeded\b|\bworked\b", low) and re.search(r"\blog\s*in|\blogin|\blogged\s*in", low):
            return "f.mins_since_login"
        if re.search(r"\boutgoing\s+payments?|\btransfers?,\s*mfs\s+cash-?outs?", low):
            return "f.mins_since_out"
        if re.search(r"\bbeneficiary\b|\badded\s+this\s+payee\b", low):
            return "counterparty.mins_since_beneficiary_add"

    # 4. Windowed features (must have `win`)
    if win is not None:
        is_distinct = bool(re.search(r"\b(?:number\s+of\s+)?different\b|\bdistinct\b|\bunique\b", low))
        is_sum = bool(re.search(r"\bsum\s+of\b|\btotal\b", low))
        is_max = bool(re.search(r"\blargest\b|\bmax(?:imum)?\b|\bhighest\b|\bbiggest\b", low))
        is_inclusive = bool(re.search(r"\bcurrent\s+event\s+also\s+counts\b|\bincluding\s+(?:this|the\s+current)\b", low))

        # A. Outgoing payments (4 kinds)
        if re.search(r"\boutgoing\s+payment|\btransfers?,\s*mfs\s+cash-?outs?,\s*card\s+payments?,?\s+(?:or|and)\s+bill\s+payments?", low):
            if is_sum:
                if win == 30 and is_inclusive:
                    return "f.out_sum_30m_inc"
                if win in (15, 30, 60, 90) and not is_inclusive:
                    return f"f.out_sum_{win}m"
                return f"__unknown__.out_sum_{win}m"
            else:
                if win in (10, 15, 20, 25, 30):
                    return f"f.out_count_{win}m"
                if win == 60:
                    return "f.out_cnt_60m"
                return f"__unknown__.out_count_{win}m"

        # B. Transfers to same payee (counterparty)
        if re.search(r"\bsame\s+payee\b|\bto\s+this\s+payee\b|\bthis\s+payee\b|\bsame\s+counterparty\b|\bthis\s+counterparty\b", low) and is_distinct:
            if win == 15:
                return "f.senders_15m"
            if win == 30:
                return "f.cp_senders_30m"
            if win == 60:
                if is_inclusive:
                    return "f.senders_to_cp_60m"
                return "f.payers_60m"
            return f"__unknown__.cp_senders_{win}m"

        # C. Device features
        if re.search(r"\bsame\s+device\b|\bfrom\s+this\s+device\b|\bon\s+this\s+device\b", low):
            if is_distinct and re.search(r"\bcustomer", low):
                return "f.dev_people_60m" if win == 60 else f"__unknown__.dev_people_{win}m"
            if re.search(r"\bfailed\b", low) and re.search(r"\blog", low):
                return "f.dev_fail_30m" if win == 30 else f"__unknown__.dev_fail_{win}m"
            if re.search(r"\b10000\b", low) and re.search(r"\btransfer", low) and re.search(r"\bmfs", low):
                return "f.dev_big_60m" if win == 60 else f"__unknown__.dev_big_{win}m"

        # D. Customer logins (failed logins or distinct devices)
        if re.search(r"\bdifferent\s+(?:values\s+of\s+(?:event\.)?device_id|devices?)\b|\bdistinct\s+devices?\b", low) and re.search(r"\blog", low):
            return "f.devices_60m" if win == 60 else f"__unknown__.devices_{win}m"

        if re.search(r"\bfailed\b", low) and re.search(r"\blog\s*in|\blogin|\blogged\s*in", low):
            if win == 25:
                return "f.failed_25m"
            if win in (20, 30, 45, 60):
                return f"f.failed_logins_{win}m"
            return f"__unknown__.failed_logins_{win}m"

        # E. Customer transfers or logins sum
        if is_sum and re.search(r"\btransfers?\s+(?:or|and)\s+logins?\b", low):
            return "f.cust_amt_60m" if win == 60 else f"__unknown__.cust_amt_{win}m"

        # F. MFS cash-outs
        if re.search(r"\bmfs\s+cash-?out", low):
            if is_distinct and re.search(r"\bagent", low):
                return "f.agents_90m" if win == 90 else f"__unknown__.agents_{win}m"
            if is_max:
                return "f.cash_max_45m" if win == 45 else f"__unknown__.cash_max_{win}m"
            if re.search(r"\bsame\s+customer\b", low):
                return "f.cash_count_60m" if win == 60 else f"__unknown__.cash_count_{win}m"
            if re.search(r"\bsame\s+account\b", low):
                return "f.cashouts_10m" if win == 10 else f"__unknown__.cashouts_{win}m"
            # Fallback if customer vs account omitted: 60 -> cash_count_60m, 10 -> cashouts_10m
            if win == 60:
                return "f.cash_count_60m"
            if win == 10:
                return "f.cashouts_10m"
            return f"__unknown__.cashouts_{win}m"

        # G. Card payments
        if re.search(r"\bcard\s+payment", low):
            if is_max:
                if win == 120:
                    return "f.card_max_120m"
                if win == 30:
                    return "f.card_max_30m"
                return f"__unknown__.card_max_{win}m"
            if re.search(r"\b100\b|\bsmall\b", low) and win == 10:
                return "f.small_card_10m"
            if win == 5:
                return "f.card_cnt_5m"
            if win == 10:
                return "f.card_count_10m"
            if win == 15:
                return "f.card_txn_15m"
            if win == 30:
                return "f.card_30m"
            return f"__unknown__.card_{win}m"

        # H. Bill payments
        if re.search(r"\bbill\s+payment", low):
            return "f.bills_20m" if win == 20 else f"__unknown__.bills_{win}m"

        # I. Account transfers (new payee sum or max)
        if re.search(r"\btransfer", low):
            if is_sum and re.search(r"\bnew\b|\bfirst_seen\b|\bnever\s+paid\b", low):
                return "f.out_new_sum_90m" if win == 90 else f"__unknown__.out_new_sum_{win}m"
            if is_max:
                return "f.tr_max_60m" if win == 60 else f"__unknown__.tr_max_{win}m"

        # Unrecognized windowed feature -> missing fact per §1.6 item 5
        return f"__unknown__.feature_{win}m"

    return None


def _resolve_fact_and_implicit_val(subj: str, low_full: str, op: str, val: Any, ctx: _MaskContext) -> tuple[str, str, Any]:
    """Map subject text to canonical keyword table fact and resolve implicit eq values."""
    full_restored = ctx.restore_strings_raw(ctx.restore_parens(subj))
    low = full_restored.lower()

    # 1. Try feature table first (covers all f.* + mins_since_beneficiary_add).
    feat = _resolve_feature(full_restored, low_full)
    if feat is not None:
        if op == "eq_implicit":
            raise CompilationError(f"Expected operator/value for feature in clause: {full_restored!r}")
        return feat, op, val

    # 2. Built-in facts
    if re.search(r"\baccount\s+balance\b|\bavailable\s+balance\b|\bcould\s+still\s+spend\b|\bbalance\s+just\s+before\b", low):
        return "account.balance", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\b(?:txn\.)?hour\b", low):
        return "txn.hour", ("eq" if op == "eq_implicit" else op), val

    if (
        re.search(r"\b(?:percent|pct|percentage)\s+of\s+(?:the\s+)?(?:customer'?s\s+)?(?:average\s+)?monthly\b|\bamount_pct_of_monthly_avg\b", low)
        or (
            re.search(r"\bamount\b", low_full)
            and re.search(r"\b(?:percent|pct|percentage)\b|%", low_full)
            and re.search(r"\bmonthly\b", low_full)
        )
    ):
        return "txn.amount_pct_of_monthly_avg", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bconfirmed\b.*\bfraud|\bfraudster\b|\bconfirmed_fraud\b", low):
        if op == "eq_implicit":
            bval = not bool(re.search(r"\bnot\b", low))
            return "counterparty.confirmed_fraud", "eq", bval
        return "counterparty.confirmed_fraud", op, val

    if re.search(r"\bnever\s+paid\s+before\b|\bpayee\s+(?:is\s+(?:not\s+)?)?new\b|\bnot\s+a\s+new\s+payee\b|\bnew\s+payee\b|\bfirst\s+time\s+paying\b|\bcounterparty\.is_new\b", low):
        if op == "eq_implicit":
            bval = not bool(re.search(r"\bnot\b", low))
            return "counterparty.is_new", "eq", bval
        return "counterparty.is_new", op, val

    if (
        re.search(r"\bfirst_seen_days\b|\bdays\s+(?:ago|since)\b.*\bfirst\s+paid\b|\bcalendar\s+in\s+dhaka\b.*\bfirst\s+paid\b", low)
        or (op in ("gt", "gte", "lt", "lte") and re.search(r"\bfirst\s+paid\b", low))
    ):
        return "counterparty.first_seen_days", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bgeo_is_home\b|\bwhether\s+(?:the\s+)?geo\s+is\s+(?:not\s+)?(?:the\s+)?(?:customer'?s\s+)?home\b|\b(?:the\s+)?(?:transaction\s+)?geo\s+is\s+(?:not\s+)?(?:the\s+)?(?:customer'?s\s+)?home\s+geo\b|\bmatches\s+(?:the\s+)?customer'?s\s+home\b|\bat\s+(?:the\s+)?customer'?s\s+home\b|\baway\s+from\s+(?:the\s+)?(?:customer'?s\s+)?home\b", low):
        if op == "eq_implicit":
            bval = not bool(re.search(r"\baway\s+from\b|\bnot\b", low))
            return "txn.geo_is_home", "eq", bval
        return "txn.geo_is_home", op, val

    # 3. Event fields (36 fields)
    if re.search(r"\bcustomer'?s?\s+segment\b|\bsegment\b", low) or (op == "eq_implicit" and _match_enum_phrase(full_restored) in {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}):
        if op == "eq_implicit":
            ev = _match_enum_phrase(full_restored)
            if ev is None:
                raise CompilationError(f"Could not resolve customer segment in: {full_restored!r}")
            return "event.customer.segment", "eq", ev
        if isinstance(val, str):
            ev = _match_enum_phrase(val)
            if ev in {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}:
                val = ev
        return "event.customer.segment", op, val

    if re.search(r"\bage\s+band\b|\bage_band\b", low) or (op == "eq_implicit" and _match_enum_phrase(full_restored) in {"18-25", "26-35", "36-45", "46-59", "60+"}):
        if op == "eq_implicit":
            ev = _match_enum_phrase(full_restored)
            if ev is None:
                raise CompilationError(f"Could not resolve age band in: {full_restored!r}")
            return "event.customer.age_band", "eq", ev
        return "event.customer.age_band", op, val

    if re.search(r"\baccount\s+age\b|\bdays\s+since\s+(?:the\s+)?(?:customer'?s\s+)?account\s+was\s+opened\b|\baccount\s+was\s+opened\b", low):
        return "event.customer.account_age_days", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\blast\s+activ(?:e|ity)\b|\blast_active_days\b|\binactive\b", low):
        return "event.customer.last_active_days", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\baverage\s+monthly\s+outgoing\b|\bavg_monthly_out\b", low):
        return "event.customer.avg_monthly_out", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bhome\s+(?:geo|city|district)\b|\busual\s+city\b", low):
        return "event.customer.home_geo", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bcustomer'?s?\s+id\b|\bcustomer\s+identifier\b", low):
        return "event.customer.id", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bentry\s+mode\b|\bhow\s+the\s+card\s+was\s+used\b", low) or (op == "eq_implicit" and _match_enum_phrase(full_restored) in {"ONLINE", "POS"}):
        if op == "eq_implicit":
            ev = _match_enum_phrase(full_restored)
            return "event.entry_mode", "eq", ev
        return "event.entry_mode", op, val

    if re.search(r"\brail\b", low) or (op == "eq_implicit" and _match_enum_phrase(full_restored) in {"NPSB", "BEFTN", "RTGS", "INTERNAL"}):
        if op == "eq_implicit":
            ev = _match_enum_phrase(full_restored)
            return "event.rail", "eq", ev
        return "event.rail", op, val

    if re.search(r"\bmemo\b", low):
        return "event.memo", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bmerchant'?s?\s+country\b", low):
        return "event.merchant.country", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bmerchant'?s?\s+category\b|\bwhat\s+the\s+merchant\s+sells\b", low):
        return "event.merchant.category", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bmerchant'?s?\s+id\b|\bthe\s+merchant\b", low):
        return "event.merchant.id", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bbiller\s+category\b|\bkind\s+of\s+bill\b", low):
        return "event.biller_category", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bsource\s+country\b|\bwhere\s+the\s+remittance\s+came\s+from\b", low):
        return "event.source_country", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bsalary\s+source\b|\bsource\s+of\s+(?:the\s+)?salary\b|\bwho\s+paid\s+the\s+salary\b", low):
        return "event.source", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bsuccess\b|\blogin\s+(?:succeeded|worked|failed)\b|\blog\s+in\s+(?:succeeded|worked|failed)\b", low):
        if op == "eq_implicit":
            return "event.success", "eq", (not bool(re.search(r"\bfailed\b|\bdid\s+not\b", low)))
        return "event.success", op, val

    if re.search(r"\bold\s+device\b|\bdevice\s+before\b", low):
        return "event.old_device_id", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bnew\s+device\b|\bdevice\s+after\b", low):
        return "event.new_device_id", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\breset\s+method\b|\bhow\s+the\s+password\s+was\s+reset\b|\bmethod\b", low):
        return "event.method", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bbeneficiary'?s?\s+account\b|\bsaved\s+payee'?s?\s+account\b", low):
        return "event.beneficiary.account_id", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bbeneficiary'?s?\s+bank\b|\bsaved\s+payee'?s?\s+bank\b", low):
        return "event.beneficiary.bank", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bbeneficiary'?s?\s+name\b|\bsaved\s+payee'?s?\s+name\b", low):
        return "event.beneficiary.name", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\b(?:payee|counterparty)'?s?\s+account\b|\baccount\s+of\s+(?:the\s+)?(?:payee|counterparty)\b", low):
        return "event.counterparty.account_id", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\b(?:payee|counterparty)'?s?\s+bank\b|\bbank\s+of\s+(?:the\s+)?(?:payee|counterparty)\b", low):
        return "event.counterparty.bank", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\b(?:payee|counterparty)'?s?\s+name\b|\bname\s+of\s+(?:the\s+)?(?:payee|counterparty)\b", low):
        return "event.counterparty.name", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bfirst_seen\b|\bdate\s+.*\bfirst\s+paid\b", low):
        return "event.counterparty.first_seen", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bagent\b", low):
        return "event.agent_id", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bcard'?s?\s+id\b|\bcustomer'?s\s+card\b|\bthe\s+card\b", low):
        return "event.card_id", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bdevice'?s?\s+id\b|\bcustomer'?s\s+device\b|\bthe\s+device\b", low):
        return "event.device_id", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bgeo\b|\bcity\s+or\s+district\b|\bwhere\s+(?:the|this)\s+event\b|\blocation\b", low):
        return "event.geo", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\baccount\s+id\b|\bcustomer'?s\s+own\s+account\b", low):
        return "event.account_id", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bref_seq\b|\bearlier\s+event\s+the\s+verdict\b", low):
        return "event.ref_seq", ("eq" if op == "eq_implicit" else op), val
    if re.search(r"\bverdict\b", low):
        if op == "eq_implicit":
            ev = _match_enum_phrase(full_restored)
            return "event.verdict", "eq", ev
        return "event.verdict", op, val

    if re.search(r"\bamount\b", low):
        return "event.amount", ("eq" if op == "eq_implicit" else op), val

    if re.search(r"\bevent\s+type\b|\btype\s+of\s+(?:the\s+)?event\b", low) or (
        op == "eq_implicit" and _match_enum_phrase(full_restored) in {
            "LOGIN", "DEVICE_CHANGE", "SIM_SWAP", "PASSWORD_RESET", "BENEFICIARY_ADD",
            "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT",
            "REMITTANCE_IN", "ANALYST_VERDICT",
        }
    ):
        if op == "eq_implicit":
            ev = _match_enum_phrase(full_restored)
            return "event.type", "eq", ev
        return "event.type", op, val

    # Unknown fact not in keyword table (§1.6 item 5): compile cleanly to a missing fact name!
    slug = re.sub(r"[^a-z0-9]+", "_", low).strip("_")[:48] or "unknown"
    if op == "eq_implicit":
        return f"__unknown__.{slug}", "eq", True
    return f"__unknown__.{slug}", op, val


def _parse_leaf(clause: str, ctx: _MaskContext) -> FactCondition:
    op, val, subj = _extract_op_and_value(clause, ctx)
    full_restored = ctx.restore_strings_raw(ctx.restore_parens(clause.replace("\x00OR\x00", "or")))
    fact, final_op, final_val = _resolve_fact_and_implicit_val(subj, full_restored.lower(), op, val, ctx)
    return FactCondition(fact=fact, op=final_op, value=final_val)


def parse_rule_text(text: str) -> ParsedRule:
    """Parse one English rule text into its exact ParsedRule AST."""
    masked, ctx = _mask_strings_and_parens(text)
    decision, reason, freeze, stop, cond_raw = _extract_outcome_and_condition(masked, ctx)
    cond_prepared = _mask_value_lists_and_boundaries(cond_raw, ctx)
    when = _parse_condition(cond_prepared, ctx)
    return ParsedRule(
        when=when,
        decision=decision,
        reason=reason,
        freeze=freeze,
        stop=stop,
    )
