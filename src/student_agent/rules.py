"""Business rules: evidence data + policy -> decision. Pure functions, no I/O.

Every number here comes from evidence data or a policy fetched through MCP; the customer's
message (``ClaimHint``) only chooses which branch to check when evidence allows several.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from .claims import ClaimHint

TOLERANCE = 0.01  # BRL: money compared after rounding to cents
CONF_HIGH = 0.9
CONF_CONFLICT = 0.8  # sources disagreed; resolved by policy
CONF_UNSUPPORTED = 0.85
CONF_INSUFFICIENT = 0.4
CONF_DEGRADED = 0.3

# primary_issue -> (cause_code, actions)
_ISSUE_CODES: dict[str, tuple[str, list[str]]] = {
    "canceled_order_paid": ("ORDER_CANCELED_PAYMENT_CAPTURED", ["REFUND_FULL_CAPTURED_AMOUNT"]),
    "unavailable_order_paid": (
        "ORDER_UNAVAILABLE_PAYMENT_CAPTURED", ["REFUND_FULL_CAPTURED_AMOUNT"]
    ),
    "late_delivery_seller": ("SELLER_LATE_HANDOVER_TO_CARRIER", ["REFUND_FREIGHT"]),
    "late_delivery_logistics": ("CARRIER_DELIVERY_DELAY", ["REFUND_FREIGHT"]),
    "valid_split_payment": ("VALID_SPLIT_PAYMENT", ["EXPLAIN_SPLIT_PAYMENT_TO_CUSTOMER"]),
    "payment_mismatch": ("CAPTURED_ABOVE_ORDER_TOTAL", ["REFUND_OVERCHARGE_DIFFERENCE"]),
    "duplicate_charge": ("DUPLICATE_CAPTURE_SAME_AUTHORIZATION", ["REFUND_DUPLICATE_CAPTURE"]),
    "refund_pending": ("REFUND_WITHIN_SLA", ["INFORM_CUSTOMER_REFUND_ETA"]),
    "refund_failed": ("REFUND_FAILED_AT_PAYMENT_PROVIDER", ["REISSUE_REFUND"]),
    "unsupported_claim": (
        "CLAIM_CONTRADICTED_BY_EVIDENCE", ["INFORM_CUSTOMER_CLAIM_NOT_SUPPORTED"]
    ),
    "insufficient_evidence": ("ORDER_NOT_FOUND", ["ESCALATE_TO_MANUAL_REVIEW"]),
}
_NO_ACTION = {"valid_split_payment", "refund_pending", "unsupported_claim"}
# (output field, order record field, shipment field) compared for source conflicts
_CONFLICT_FIELDS = (
    ("delivered_at", "order_delivered_customer_date", "delivered_at"),
    ("handed_to_carrier_at", "order_delivered_carrier_date", "handed_to_carrier_at"),
    ("estimated_delivery_date", "order_estimated_delivery_date", "estimated_delivery_date"),
)


@dataclass
class Bundle:
    """Evidence data one case gathered. ``None`` = the source could not be reached."""

    order_id: str
    received_at: str
    order: dict[str, Any] | None
    items: list[dict[str, Any]] | None
    payments: list[dict[str, Any]] | None
    shipment: dict[str, Any] | None
    refunds: list[dict[str, Any]] | None
    policies: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class Decision:
    primary_issue: str
    case_status: str
    confidence: float
    domains: list[str]
    policy_topics: list[str]
    refund_lines: list[dict[str, Any]]
    responsible: list[dict[str, Any]]
    cause_codes: list[str]
    actions: list[str]
    data_conflicts: list[dict[str, Any]]
    entities: dict[str, list[str]]


@dataclass
class _Diagnosis:
    issue: str
    domains: list[str]
    topics: list[str]
    cause: str | None = None  # overrides the default cause code


# --- small helpers ---------------------------------------------------------------------

def _ts(value: str) -> datetime:
    """Parse evidence ('2018-03-05 10:00:00') or input ('2018-03-05T10:00:00Z') time."""
    return datetime.fromisoformat(value.replace("Z", "").replace("T", " "))


def _money(value: float) -> float:
    return round(value + 0.0, 2)


def _found(record: dict[str, Any] | None) -> bool:
    return record is not None and record.get("found", True) is not False


def latest_shipping_limit(items: list[dict[str, Any]]) -> datetime | None:
    limits = [_ts(i["shipping_limit_date"]) for i in items if i.get("shipping_limit_date")]
    return max(limits) if limits else None


def is_late(delivered_at: str, estimated: str) -> bool:
    """Late to the customer: compare calendar days only (late_delivery policy)."""
    return _ts(delivered_at).date() > _ts(estimated).date()


def seller_handed_late(handed_at: str, items: list[dict[str, Any]]) -> bool:
    """Seller fault: handed to the carrier after the latest shipping_limit_date (date AND time)."""
    limit = latest_shipping_limit(items)
    return limit is not None and _ts(handed_at) > limit


def _expected_total(items: list[dict[str, Any]]) -> float:
    return _money(sum(i["price"] + i["freight_value"] for i in items))


def _duplicates(payments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Captures repeating an earlier capture with the same authorization_id and amount."""
    groups: dict[tuple[str, float], list[dict[str, Any]]] = defaultdict(list)
    for p in sorted(payments, key=lambda p: p.get("payment_sequential", 0)):
        groups[(p["authorization_id"], _money(p["payment_value"]))].append(p)
    return [extra for group in groups.values() for extra in group[1:]]


def classify_payments(payments: list[dict[str, Any]], items: list[dict[str, Any]]) -> str:
    """'duplicate' | 'overcharge' | 'split' | 'single' | 'none' (payments policy)."""
    if not payments:
        return "none"
    if _duplicates(payments):
        return "duplicate"
    paid = _money(sum(p["payment_value"] for p in payments))
    if paid > _expected_total(items) + TOLERANCE:
        return "overcharge"
    if len(payments) > 1 and abs(paid - _expected_total(items)) <= TOLERANCE:
        return "split"
    return "single"


def _authoritative_source(policies: dict[str, dict[str, Any]]) -> str | None:
    rule = str(policies.get("data_sources", {}).get("delivery_date", "")).lower()
    if "shipment" in rule or "carrier tracking" in rule:
        return "shipment"
    if "order" in rule:
        return "order"
    return None


def _conflicts(b: Bundle) -> list[dict[str, Any]]:
    if not (_found(b.order) and _found(b.shipment)):
        return []
    assert b.order is not None and b.shipment is not None
    selected = _authoritative_source(b.policies)
    out = []
    for name, order_field, shipment_field in _CONFLICT_FIELDS:
        a, s = b.order.get(order_field), b.shipment.get(shipment_field)
        if a and s and _ts(a) != _ts(s):
            out.append({
                "field": name, "sources": ["order", "shipment"], "selected_source": selected,
                "resolution_code": "CARRIER_TRACKING_AUTHORITATIVE" if selected == "shipment"
                else ("ORDER_RECORD_AUTHORITATIVE" if selected == "order" else "UNRESOLVED"),
            })
    return out


def _delivered_at(b: Bundle) -> str | None:
    """Delivery date from the source the data_sources policy trusts (shipment by default)."""
    order_value = (b.order or {}).get("order_delivered_customer_date")
    if not _found(b.shipment):
        return order_value
    assert b.shipment is not None
    if _authoritative_source(b.policies) == "order" and order_value:
        return order_value
    return b.shipment.get("delivered_at")


# --- diagnosis -------------------------------------------------------------------------

def _insufficient(cause: str) -> _Diagnosis:
    return _Diagnosis("insufficient_evidence", ["order"], [], cause)


def _diagnose(b: Bundle, hint: ClaimHint) -> _Diagnosis:
    if b.order is None:
        return _insufficient("ORDER_SOURCE_UNAVAILABLE")
    if not _found(b.order):
        return _insufficient("ORDER_NOT_FOUND")
    status = b.order.get("order_status")

    if b.refunds is None and (status in ("canceled", "unavailable") or "refund" in hint.families):
        return _insufficient("REFUND_SOURCE_UNAVAILABLE")
    if b.refunds:
        statuses = {r.get("status") for r in b.refunds}
        if "failed" in statuses:
            return _Diagnosis("refund_failed", ["order", "refund"], ["refund_sla"])
        if "pending" in statuses:
            return _Diagnosis("refund_pending", ["order", "refund"], ["refund_sla"])

    if status in ("canceled", "unavailable"):
        if b.payments is None:
            return _insufficient("PAYMENT_SOURCE_UNAVAILABLE")
        issue = "canceled_order_paid" if status == "canceled" else "unavailable_order_paid"
        domains = ["order", "payment"] if status == "canceled" else ["order", "item", "payment"]
        if not b.payments:  # nothing was captured: the "charged" claim is contradicted
            return _Diagnosis("unsupported_claim", domains, ["refund"])
        return _Diagnosis(issue, domains, ["refund"])

    if hint.families & {"late", "not_received"}:
        if b.shipment is None or b.items is None:
            return _insufficient("SHIPMENT_SOURCE_UNAVAILABLE")
        delivered = _delivered_at(b)
        if not delivered:
            return _insufficient("DELIVERY_NOT_RECORDED")
        estimated = b.order.get("order_estimated_delivery_date")
        if "late" in hint.families and estimated and is_late(delivered, estimated):
            seller = _found(b.shipment) and seller_handed_late(
                b.shipment["handed_to_carrier_at"], b.items)  # type: ignore[index]
            issue = "late_delivery_seller" if seller else "late_delivery_logistics"
            return _Diagnosis(issue, ["order", "item", "shipment"], ["late_delivery"])
        return _Diagnosis("unsupported_claim", ["order", "shipment"], ["late_delivery"])

    if b.payments is None or b.items is None:
        return _insufficient("PAYMENT_SOURCE_UNAVAILABLE")
    kind = classify_payments(b.payments, b.items)
    if kind == "duplicate":
        return _Diagnosis("duplicate_charge", ["order", "payment"], ["payments"])
    if kind == "overcharge":
        return _Diagnosis("payment_mismatch", ["order", "item", "payment"], ["payments"])
    if kind == "split":
        return _Diagnosis("valid_split_payment", ["order", "item", "payment"], ["payments"])
    return _Diagnosis("unsupported_claim", ["order", "item", "payment"], ["payments"])


def required_policy_topics(b: Bundle, hint: ClaimHint) -> list[str]:
    """Policy topics the policy agent must fetch for this case."""
    topics = list(_diagnose(b, hint).topics)
    if _conflicts(b):
        topics.append("data_sources")
    return topics


# --- decision --------------------------------------------------------------------------

def _refund_lines(issue: str, b: Bundle) -> list[dict[str, Any]]:
    payments, items = b.payments or [], b.items or []
    if issue in ("canceled_order_paid", "unavailable_order_paid"):
        code = "REFUND_CANCELED_ORDER" if issue == "canceled_order_paid" else (
            "REFUND_UNAVAILABLE_ORDER")
        return [{"reason_code": code, "amount_brl": _money(sum(p["payment_value"]
                 for p in payments)), "entity_id": b.order_id}]
    if issue in ("late_delivery_seller", "late_delivery_logistics"):
        return [{"reason_code": "LATE_DELIVERY_FREIGHT",
                 "amount_brl": _money(sum(i["freight_value"] for i in items)),
                 "entity_id": b.order_id}]
    if issue == "payment_mismatch":
        diff = _money(sum(p["payment_value"] for p in payments) - _expected_total(items))
        entity = payments[0]["payment_reference"] if len(payments) == 1 else b.order_id
        return [{"reason_code": "OVERCHARGE_DIFFERENCE", "amount_brl": diff, "entity_id": entity}]
    if issue == "duplicate_charge":
        return [{"reason_code": "DUPLICATE_CAPTURE", "amount_brl": _money(p["payment_value"]),
                 "entity_id": p["payment_reference"]} for p in _duplicates(payments)]
    if issue == "refund_failed":
        return [{"reason_code": "REISSUE_FAILED_REFUND", "amount_brl": _money(r["amount"]),
                 "entity_id": r["refund_id"]}
                for r in b.refunds or [] if r.get("status") == "failed"]
    return []


def _responsible(issue: str, b: Bundle) -> list[dict[str, Any]]:
    sellers = list(dict.fromkeys(i["seller_id"] for i in b.items or []))
    if issue == "insufficient_evidence":
        return [{"party_type": "unknown", "party_id": None}]
    if issue == "canceled_order_paid":
        return [{"party_type": "platform", "party_id": None}]
    if issue == "unavailable_order_paid":
        if sellers:
            return [{"party_type": "seller", "party_id": s} for s in sellers]
        return [{"party_type": "platform", "party_id": None}]
    if issue == "late_delivery_seller":
        return [{"party_type": "seller", "party_id": s} for s in sellers]
    if issue == "late_delivery_logistics":
        carrier = (b.shipment or {}).get("carrier_id")
        return [{"party_type": "logistics_provider", "party_id": carrier}]
    if issue in ("payment_mismatch", "duplicate_charge", "refund_failed"):
        return [{"party_type": "payment_provider", "party_id": None}]
    return []


def _entities(b: Bundle, domains: list[str]) -> dict[str, list[str]]:
    def unique(values: Any) -> list[str]:
        return list(dict.fromkeys(v for v in values if v))

    items = b.items or [] if "item" in domains else []
    payment_refs = [p["payment_reference"] for p in b.payments or []] if "payment" in domains \
        else []
    if "refund" in domains:
        payment_refs += [r.get("payment_reference") for r in b.refunds or []]
    shipment = b.shipment if "shipment" in domains and _found(b.shipment) else None
    return {
        "order_ids": [b.order_id],
        "item_ids": unique(i["item_id"] for i in items),
        "seller_ids": unique(i["seller_id"] for i in items),
        "payment_references": unique(payment_refs),
        "shipment_ids": unique([shipment.get("shipment_id")] if shipment else []),
    }


def _refund_overdue(b: Bundle) -> bool:
    days = b.policies.get("refund_sla", {}).get("processing_days")
    if not isinstance(days, int | float):
        return False
    return any(
        r.get("status") == "pending"
        and _ts(b.received_at) > _ts(r["requested_at"]) + timedelta(days=days)
        for r in b.refunds or []
    )


def decide(b: Bundle, hint: ClaimHint) -> Decision:
    diagnosis = _diagnose(b, hint)
    issue = diagnosis.issue
    conflicts = _conflicts(b)
    topics = required_policy_topics(b, hint)
    cause, actions = _ISSUE_CODES[issue]
    cause = diagnosis.cause or cause
    if issue == "insufficient_evidence":
        status, confidence = "needs_investigation", CONF_INSUFFICIENT
    elif issue in _NO_ACTION:
        status = "no_action"
        confidence = CONF_UNSUPPORTED if issue == "unsupported_claim" else CONF_HIGH
    else:
        status, confidence = "action_required", CONF_HIGH
    if conflicts:
        confidence = min(confidence, CONF_CONFLICT)
    lines = _refund_lines(issue, b)
    causes = [cause]

    if issue == "refund_pending" and _refund_overdue(b):
        status, confidence = "needs_investigation", 0.5
        causes, actions = ["REFUND_PENDING_PAST_SLA"], ["ESCALATE_OVERDUE_REFUND"]

    missing = [t for t in topics if t not in b.policies]
    unresolved = any(c["selected_source"] is None for c in conflicts)
    if missing or unresolved:  # never apply a rule whose policy we could not read
        status, confidence, lines = "needs_investigation", CONF_DEGRADED, []
        causes = causes + ["POLICY_UNAVAILABLE"]
        actions = ["ESCALATE_TO_MANUAL_REVIEW"]

    return Decision(
        primary_issue=issue, case_status=status, confidence=confidence,
        domains=diagnosis.domains, policy_topics=topics, refund_lines=lines,
        responsible=_responsible(issue, b), cause_codes=causes, actions=actions,
        data_conflicts=conflicts, entities=_entities(b, diagnosis.domains),
    )
