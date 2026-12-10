"""Business rules on synthetic evidence data (field names as served by the MCP gateway)."""

from __future__ import annotations

import pytest

from student_agent.claims import ClaimHint
from student_agent.rules import (
    Bundle,
    classify_payments,
    decide,
    is_late,
    required_policy_topics,
    seller_handed_late,
)

OID = "o" * 32
POLICIES = {
    "refund": {"topic": "refund", "refund_line_entity": "order_id"},
    "late_delivery": {"topic": "late_delivery"},
    "refund_sla": {"topic": "refund_sla", "processing_days": 15},
    "payments": {"topic": "payments"},
    "data_sources": {
        "topic": "data_sources",
        "delivery_date": "Carrier tracking (shipment) is authoritative over the order record.",
    },
}


def hint(*families: str) -> ClaimHint:
    return ClaimHint(frozenset(families), None)


def order(status: str = "delivered", delivered: str | None = "2018-03-08 12:00:00",
          estimated: str = "2018-03-10 00:00:00") -> dict:
    return {
        "order_id": OID, "order_status": status,
        "order_delivered_carrier_date": "2018-03-01 10:00:00",
        "order_delivered_customer_date": delivered,
        "order_estimated_delivery_date": estimated,
    }


def item(n: int = 1, price: float = 80.0, freight: float = 20.0,
         limit: str = "2018-03-02 10:00:00", seller: str = "seller_a") -> dict:
    return {"item_id": f"{OID}#{n}", "seller_id": seller, "product_id": "p1",
            "shipping_limit_date": limit, "price": price, "freight_value": freight}


def pay(ref: str, value: float, auth: str | None = None, seq: int = 1) -> dict:
    return {"payment_reference": ref, "authorization_id": auth or f"auth_{ref}",
            "payment_sequential": seq, "payment_value": value, "status": "captured"}


def shipment(delivered: str | None = "2018-03-08 12:00:00",
             handed: str = "2018-03-01 10:00:00") -> dict:
    return {"shipment_id": "shp_1", "carrier_id": "carrier_x", "handed_to_carrier_at": handed,
            "estimated_delivery_date": "2018-03-10 00:00:00", "delivered_at": delivered,
            "status": "delivered"}


def bundle(**overrides) -> Bundle:
    base = {
        "order_id": OID, "received_at": "2018-03-20T10:00:00Z",
        "order": order(), "items": [item()], "payments": [pay("pay_1", 100.0)],
        "shipment": shipment(), "refunds": [], "policies": dict(POLICIES),
    }
    base.update(overrides)
    return Bundle(**base)


def total(decision) -> float:
    return round(sum(line["amount_brl"] for line in decision.refund_lines), 2)


# --- helpers ---------------------------------------------------------------------------

def test_same_day_later_hour_is_seller_fault() -> None:
    items = [item(limit="2018-03-05 10:00:00")]
    assert seller_handed_late("2018-03-05 18:00:00", items) is True
    assert seller_handed_late("2018-03-05 09:59:59", items) is False


def test_lateness_uses_calendar_day() -> None:
    assert is_late("2018-03-10 23:59:00", "2018-03-10 00:00:00") is False
    assert is_late("2018-03-11 00:01:00", "2018-03-10 00:00:00") is True


def test_split_vs_overcharge_vs_duplicate() -> None:
    items = [item(price=80.0, freight=20.0)]
    split = [pay("p1", 33.33), pay("p2", 33.33), pay("p3", 33.34)]
    assert classify_payments(split, items) == "split"
    assert classify_payments([pay("p1", 60.0), pay("p2", 50.0)], items) == "overcharge"
    dup = [pay("p1", 100.0, auth="a1", seq=1), pay("p2", 100.0, auth="a1", seq=2)]
    assert classify_payments(dup, items) == "duplicate"
    assert classify_payments([pay("p1", 100.0)], items) == "single"
    assert classify_payments([], items) == "none"


# --- the 11 issue types ----------------------------------------------------------------

def test_order_not_found_is_insufficient_evidence() -> None:
    d = decide(bundle(order={"order_id": OID, "found": False}, items=[], payments=[],
                      shipment={"order_id": OID, "found": False}), hint("no_update"))
    assert (d.primary_issue, d.case_status) == ("insufficient_evidence", "needs_investigation")
    assert d.confidence <= 0.4 and d.refund_lines == []
    assert d.domains == ["order"]
    assert d.responsible == [{"party_type": "unknown", "party_id": None}]


def test_canceled_order_paid_refunds_full_capture() -> None:
    d = decide(bundle(order=order("canceled", delivered=None), shipment=None), hint("cancel"))
    assert (d.primary_issue, d.case_status) == ("canceled_order_paid", "action_required")
    assert d.refund_lines == [
        {"reason_code": "REFUND_CANCELED_ORDER", "amount_brl": 100.0, "entity_id": OID}
    ]
    assert d.policy_topics == ["refund"]


def test_unavailable_order_paid_without_items() -> None:
    d = decide(bundle(order=order("unavailable", delivered=None), items=[],
                      payments=[pay("pay_1", 61.19)], shipment=None), hint("unavailable"))
    assert d.primary_issue == "unavailable_order_paid"
    assert total(d) == 61.19
    assert d.entities["seller_ids"] == []
    assert d.responsible[0]["party_type"] == "platform"


def test_late_delivery_seller() -> None:
    d = decide(bundle(order=order(delivered="2018-03-12 09:00:00"),
                      shipment=shipment(delivered="2018-03-12 09:00:00",
                                        handed="2018-03-02 18:00:00")),
               hint("late"))
    assert d.primary_issue == "late_delivery_seller"
    assert d.responsible == [{"party_type": "seller", "party_id": "seller_a"}]
    assert d.refund_lines == [
        {"reason_code": "LATE_DELIVERY_FREIGHT", "amount_brl": 20.0, "entity_id": OID}
    ]
    assert set(d.domains) == {"order", "item", "shipment"}


def test_late_delivery_logistics() -> None:
    d = decide(bundle(order=order(delivered="2018-03-12 09:00:00"),
                      shipment=shipment(delivered="2018-03-12 09:00:00")), hint("late"))
    assert d.primary_issue == "late_delivery_logistics"
    assert d.responsible == [{"party_type": "logistics_provider", "party_id": "carrier_x"}]
    assert total(d) == 20.0


def test_valid_split_payment() -> None:
    d = decide(bundle(payments=[pay("p1", 40.0), pay("p2", 60.0)]), hint("multiple_charges"))
    assert (d.primary_issue, d.case_status) == ("valid_split_payment", "no_action")
    assert d.refund_lines == [] and d.policy_topics == ["payments"]


def test_payment_mismatch_refunds_difference_on_single_capture() -> None:
    d = decide(bundle(payments=[pay("pay_1", 121.47)]), hint("overcharge"))
    assert d.primary_issue == "payment_mismatch"
    assert d.refund_lines == [
        {"reason_code": "OVERCHARGE_DIFFERENCE", "amount_brl": 21.47, "entity_id": "pay_1"}
    ]


def test_duplicate_charge_refunds_the_second_capture() -> None:
    payments = [pay("pay_1", 100.0, auth="a1", seq=1), pay("pay_2", 100.0, auth="a1", seq=2)]
    d = decide(bundle(payments=payments), hint("multiple_charges"))
    assert d.primary_issue == "duplicate_charge"
    assert d.refund_lines == [
        {"reason_code": "DUPLICATE_CAPTURE", "amount_brl": 100.0, "entity_id": "pay_2"}
    ]
    assert d.entities["payment_references"] == ["pay_1", "pay_2"]


def _refund(status: str, **extra) -> dict:
    return {"refund_id": "rf_1", "order_id": OID, "payment_reference": "pay_1",
            "amount": 100.0, "requested_at": "2018-03-10 10:00:00",
            "expected_by": "2018-03-25 10:00:00", "status": status, **extra}


def test_refund_pending_within_sla() -> None:
    d = decide(bundle(order=order("canceled", delivered=None), shipment=None,
                      refunds=[_refund("pending")]), hint("cancel", "refund"))
    assert (d.primary_issue, d.case_status) == ("refund_pending", "no_action")
    assert d.refund_lines == [] and d.policy_topics == ["refund_sla"]


def test_refund_failed_reissues_refund_amount() -> None:
    d = decide(bundle(order=order("canceled", delivered=None), shipment=None,
                      refunds=[_refund("failed", failure_reason="account_closed")]),
               hint("cancel", "refund"))
    assert (d.primary_issue, d.case_status) == ("refund_failed", "action_required")
    assert d.refund_lines == [
        {"reason_code": "REISSUE_FAILED_REFUND", "amount_brl": 100.0, "entity_id": "rf_1"}
    ]
    assert d.responsible == [{"party_type": "payment_provider", "party_id": None}]


def test_customer_claims_late_but_on_time() -> None:
    d = decide(bundle(), hint("late"))
    assert (d.primary_issue, d.case_status) == ("unsupported_claim", "no_action")
    assert d.refund_lines == [] and "shipment" in d.domains


def test_never_received_but_delivered_is_unsupported() -> None:
    assert decide(bundle(), hint("not_received")).primary_issue == "unsupported_claim"


def test_delivered_at_conflict_uses_policy_source() -> None:
    d = decide(bundle(order=order(delivered="2018-03-10 20:00:00"),
                      shipment=shipment(delivered="2018-03-11 05:00:00")), hint("late"))
    assert d.data_conflicts == [{
        "field": "delivered_at", "sources": ["order", "shipment"],
        "selected_source": "shipment", "resolution_code": "CARRIER_TRACKING_AUTHORITATIVE",
    }]
    # shipment says 11th > estimated 10th: late, although the order record says on time
    assert d.primary_issue == "late_delivery_logistics"
    assert "data_sources" in d.policy_topics


# --- degradation -----------------------------------------------------------------------

def test_missing_payments_source_degrades() -> None:
    d = decide(bundle(payments=None), hint("multiple_charges"))
    assert (d.primary_issue, d.case_status) == ("insufficient_evidence", "needs_investigation")
    assert d.refund_lines == []


def test_missing_policy_degrades_to_needs_investigation() -> None:
    policies = dict(POLICIES)
    del policies["payments"]
    d = decide(bundle(payments=[pay("pay_1", 121.47)], policies=policies), hint("overcharge"))
    assert d.case_status == "needs_investigation" and d.refund_lines == []
    assert d.confidence <= 0.4


@pytest.mark.parametrize(
    ("kwargs", "families", "topics"),
    [
        ({"order": {"order_id": OID, "found": False}}, ("no_update",), []),
        ({"payments": [pay("p1", 40.0), pay("p2", 60.0)]}, ("multiple_charges",), ["payments"]),
        ({"order": order(delivered="2018-03-10 20:00:00"),
          "shipment": shipment(delivered="2018-03-11 05:00:00")}, ("late",),
         ["late_delivery", "data_sources"]),
    ],
)
def test_required_policy_topics(kwargs, families, topics) -> None:
    assert required_policy_topics(bundle(**kwargs), hint(*families)) == topics
