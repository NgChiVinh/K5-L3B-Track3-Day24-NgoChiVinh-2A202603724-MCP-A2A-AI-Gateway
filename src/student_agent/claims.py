"""Read the customer's message with rules (no LLM).

The result is only a *hint* about what the customer complains about: it picks which branch
the coordinator checks first. The customer's words are never evidence; amounts and dates
always come from MCP evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# family -> pattern (case-insensitive). One message may match several families.
_FAMILIES: dict[str, re.Pattern[str]] = {
    "cancel": re.compile(r"\bcancel(?:l)?ed\b"),
    "refund": re.compile(r"\brefund\b(?!\s+(?:me|of the shipping|the extra))|received my refund"),
    "unavailable": re.compile(r"out of stock|unavailable"),
    "multiple_charges": re.compile(
        r"charged twice|charge twice|more than one charge|double charge|several payments"
    ),
    "overcharge": re.compile(r"charged more than|does not match"),
    "payment": re.compile(r"wrong with the payment"),
    "late": re.compile(r"\blate\b|after the promised date"),
    "not_received": re.compile(r"never received"),
    "no_update": re.compile(r"never heard back"),
}
_AMOUNT = re.compile(r"R\$\s*([0-9]+(?:\.[0-9]{1,2})?)")


@dataclass(frozen=True)
class ClaimHint:
    families: frozenset[str]
    claimed_amount: float | None


def parse_claim(message: str) -> ClaimHint:
    text = message.lower()
    families = frozenset(name for name, pattern in _FAMILIES.items() if pattern.search(text))
    amount = _AMOUNT.search(message)
    return ClaimHint(families, float(amount.group(1)) if amount else None)
