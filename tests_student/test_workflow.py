"""solve_case end to end on a fake evidence source, through the real ResilientGateway and
TraceWriter (both validate against the course contracts)."""

from __future__ import annotations

import asyncio
import itertools
import json
from pathlib import Path
from typing import Any

import pytest

from student_agent.contracts import Contracts
from student_agent.resilience import ResilientGateway
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case, verify_output

SCHEMAS = Path(__file__).resolve().parents[1] / "contracts" / "schemas"
CID = "L3A_MOCK_013"
OID = "c1ca2478a5335407d83a9fa4ff2363c5"
DOMAINS = {"get_order": "order", "get_order_items": "item", "get_payments": "payment",
           "get_shipment": "shipment", "get_refunds": "refund", "get_policy": "policy"}

DATA: dict[str, Any] = {
    "get_order": {"order_id": OID, "order_status": "delivered",
                  "order_delivered_carrier_date": "2017-12-29 17:29:03",
                  "order_delivered_customer_date": "2018-01-10 20:35:28",
                  "order_estimated_delivery_date": "2018-01-29 00:00:00"},
    "get_order_items": {"order_id": OID, "found": True, "items": [
        {"item_id": f"{OID}#1", "seller_id": "seller_a", "product_id": "p1",
         "shipping_limit_date": "2018-01-04 02:29:25", "price": 108.0, "freight_value": 18.33}]},
    "get_payments": {"order_id": OID, "found": True, "payments": [
        {"payment_reference": "pay_1", "authorization_id": "auth_88ab", "payment_sequential": 1,
         "payment_value": 126.33, "status": "captured"},
        {"payment_reference": "pay_2", "authorization_id": "auth_88ab", "payment_sequential": 2,
         "payment_value": 126.33, "status": "captured"}]},
    "get_shipment": {"order_id": OID, "shipment_id": "shp_1", "carrier_id": "carrier_x",
                     "handed_to_carrier_at": "2017-12-29 17:29:03",
                     "estimated_delivery_date": "2018-01-29 00:00:00",
                     "delivered_at": "2018-01-10 20:35:28", "status": "delivered"},
    "get_refunds": {"order_id": OID, "found": True, "refunds": []},
}
POLICIES = {"payments": {"topic": "payments", "duplicate_capture": "refund the duplicate"},
            "late_delivery": {"topic": "late_delivery"}}


class FakeSource:
    """Stands in for the MCP server: fresh evidence_ref per call, optional failing tools."""

    def __init__(self, failing: set[str] | None = None) -> None:
        self.failing = failing or set()
        self.calls: list[str] = []
        self._ids = itertools.count(1)

    async def list_tools(self) -> list[str]:
        return sorted(DOMAINS)

    async def call(self, tool_name: str, *, case_id: str, **arguments: str) -> dict[str, Any]:
        self.calls.append(tool_name)
        assert case_id == CID
        if tool_name in self.failing:
            raise RuntimeError("503 service unavailable, try again")
        data = POLICIES[arguments["topic"]] if tool_name == "get_policy" else DATA[tool_name]
        return {"schema_version": "day24-mcp-evidence-v1",
                "evidence_ref": f"ev_MOCK_{next(self._ids):024d}",
                "result_hash": "sha256:" + "0" * 64, "domain": DOMAINS[tool_name], "data": data}


async def _no_sleep(_: float) -> None:
    return None


def run(tmp_path: Path, message: str, failing: set[str] | None = None):
    source = FakeSource(failing)
    gateway = ResilientGateway(source, sleep=_no_sleep)
    trace = TraceWriter(tmp_path / "trace.jsonl", Contracts(SCHEMAS))
    case = {"case_id": CID, "channel": "chat", "received_at": "2018-01-20T10:00:00Z",
            "customer_id": "c1", "referenced_order_ids": [OID], "customer_message": message}
    output = asyncio.run(solve_case(case, gateway, trace))
    events = [json.loads(line) for line in (tmp_path / "trace.jsonl").read_text().splitlines()]
    return output, events, source


DUP_MSG = f"I see the same charge twice for order {OID}."


def test_output_matches_schema_and_issue(tmp_path: Path) -> None:
    output, _, _ = run(tmp_path, DUP_MSG)
    Contracts(SCHEMAS).validate_output(output, "output")
    assert output["assessment"]["primary_issue"] == "duplicate_charge"
    assert output["financial_resolution"]["recommended_refund_brl"] == 126.33


def test_trace_order_per_agent(tmp_path: Path) -> None:
    _, events, _ = run(tmp_path, DUP_MSG)
    for agent in ("order-agent", "payment-agent", "policy-agent"):
        kinds = [e["event_type"] for e in events
                 if e.get("target") == agent or e["actor"] == agent]
        assert kinds[0] == "task_assigned"
        assert "tool_result_consumed" in kinds
        assert kinds[-1] == "handoff"
        assert kinds.index("tool_result_consumed") < kinds.index("handoff")
    assert events[-1]["event_type"] == "verification_completed"
    assert events[-1]["actor"] == "verifier"
    assert events[-1]["decision_code"] == "PASS"


def test_every_cited_ref_was_consumed(tmp_path: Path) -> None:
    output, events, _ = run(tmp_path, DUP_MSG)
    consumed = {ref for e in events if e["event_type"] == "tool_result_consumed"
                for ref in e["evidence_refs"]}
    assert output["evidence_refs"]
    assert set(output["evidence_refs"]) <= consumed


def test_cites_only_relevant_domains(tmp_path: Path) -> None:
    output, events, _ = run(tmp_path, DUP_MSG)
    by_ref = {ref: e["tool_name"] for e in events if e["event_type"] == "tool_result_consumed"
              for ref in e["evidence_refs"]}
    cited_tools = {by_ref[ref] for ref in output["evidence_refs"]}
    assert cited_tools == {"get_order", "get_payments", "get_policy"}


def test_shipment_outage_degrades(tmp_path: Path) -> None:
    output, _, source = run(tmp_path, f"Order {OID} arrived 22 days late.", {"get_shipment"})
    assert source.calls.count("get_shipment") == 3  # bounded retry, then give up
    assert output["assessment"]["case_status"] == "needs_investigation"
    assert output["financial_resolution"]["recommended_refund_brl"] == 0
    assert output["evidence_refs"]  # still cites what it did receive


def test_order_outage_raises_for_cli_fallback(tmp_path: Path) -> None:
    from student_agent.resilience import GatewayError

    with pytest.raises(GatewayError):
        run(tmp_path, DUP_MSG, {"get_order"})


def test_verifier_blocks_unconsumed_ref(tmp_path: Path) -> None:
    output, events, _ = run(tmp_path, DUP_MSG)
    consumed = {ref for e in events if e["event_type"] == "tool_result_consumed"
                for ref in e["evidence_refs"]}
    forged = dict(output, evidence_refs=output["evidence_refs"] + ["ev_MOCK_" + "9" * 24])
    checked, code = verify_output(forged, consumed)
    assert code.startswith("DOWNGRADED_")
    assert "ev_MOCK_" + "9" * 24 not in checked["evidence_refs"]
    assert checked["assessment"]["case_status"] == "needs_investigation"
    assert checked["assessment"]["confidence"] <= 0.4


def test_verifier_blocks_refund_total_mismatch(tmp_path: Path) -> None:
    output, events, _ = run(tmp_path, DUP_MSG)
    consumed = set(output["evidence_refs"])
    broken = json.loads(json.dumps(output))
    broken["financial_resolution"]["recommended_refund_brl"] = 999.0
    checked, code = verify_output(broken, consumed)
    assert code == "DOWNGRADED_REFUND_TOTAL_MISMATCH"
    assert checked["financial_resolution"]["recommended_refund_brl"] == 0
