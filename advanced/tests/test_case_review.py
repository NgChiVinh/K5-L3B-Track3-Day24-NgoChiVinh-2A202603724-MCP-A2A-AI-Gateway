"""case-review MCP App server, tested with the in-process MCP client."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from case_review.server import APP_URI, build_server
from mcp import Client

pytestmark = pytest.mark.anyio

CID = "L3A_MOCK_013"
REF_ORDER = "ev_MOCK_" + "a" * 32
REF_PAY = "ev_MOCK_" + "b" * 32
REF_ORPHAN = "ev_MOCK_" + "c" * 32  # cited in the output, never consumed in the trace


def _output() -> dict:
    return {
        "schema_version": "day24-l3a-output-v2", "case_id": CID,
        "assessment": {"primary_issue": "duplicate_charge", "case_status": "action_required",
                       "confidence": 0.9},
        "affected_entities": {"order_ids": ["o1"], "item_ids": [], "seller_ids": [],
                              "payment_references": ["pay_1", "pay_2"], "shipment_ids": []},
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": "DUPLICATE_CAPTURE", "rank": 1}],
            "responsible_parties": [{"party_type": "payment_provider", "party_id": None}]},
        "evidence_refs": [REF_ORDER, REF_PAY, REF_ORPHAN],
        "data_conflicts": [],
        "financial_resolution": {"currency": "BRL", "recommended_refund_brl": 126.33,
                                 "refund_lines": [{"reason_code": "DUPLICATE_CAPTURE",
                                                   "amount_brl": 126.33, "entity_id": "pay_2"}]},
        "resolution_actions": ["REFUND_DUPLICATE_CAPTURE"],
    }


def _event(n: int, event_type: str, actor: str, **extra) -> dict:
    return {"schema_version": "day24-trace-event-v1", "event_id": f"evt_{n:012d}",
            "case_id": extra.pop("case_id", CID), "event_type": event_type,
            "occurred_at": f"2026-12-10T09:00:{n:02d}Z", "actor": actor, **extra}


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "outputs").mkdir()
    (tmp_path / "traces").mkdir()
    (tmp_path / "outputs" / f"{CID}.json").write_text(json.dumps(_output()), encoding="utf-8")
    events = [
        _event(1, "case_received", "coordinator"),
        _event(2, "task_assigned", "coordinator", target="order-agent",
               decision_code="LOOKUP_ORDER"),
        _event(3, "tool_result_consumed", "order-agent", tool_name="get_order",
               evidence_refs=[REF_ORDER]),
        _event(4, "tool_result_consumed", "payment-agent", tool_name="get_payments",
               evidence_refs=[REF_PAY]),
        _event(5, "verification_completed", "verifier", decision_code="PASS",
               evidence_refs=[REF_ORDER, REF_PAY, REF_ORPHAN]),
        _event(6, "tool_result_consumed", "order-agent", tool_name="get_order",
               evidence_refs=[REF_ORPHAN], case_id="L3A_MOCK_099"),  # other case: no link
        _event(7, "case_finalized", "coordinator"),
    ]
    (tmp_path / "traces" / "trace.jsonl").write_text(
        "".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
    return tmp_path


async def test_tools_carry_ui_meta(root: Path) -> None:
    async with Client(build_server(root)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert {"review_case", "flag_case", "list_cases", "list_flagged"} <= set(tools)
    assert tools["review_case"].meta["ui"]["resourceUri"] == APP_URI
    assert tools["flag_case"].meta["ui"]["visibility"] == ["app"]


async def test_ui_resource_is_mcp_app_html(root: Path) -> None:
    async with Client(build_server(root)) as client:
        result = await client.read_resource(APP_URI)
    content = result.contents[0]
    assert content.mime_type == "text/html;profile=mcp-app"
    assert "<html" in content.text and "innerHTML" not in content.text
    assert "<script src=" not in content.text  # self-contained, no CDN


async def test_review_case_links_refs_to_agents(root: Path) -> None:
    async with Client(build_server(root)) as client:
        result = await client.call_tool("review_case", {"case_id": CID})
    assert not result.is_error
    data = result.structured_content
    assert data["assessment"]["primary_issue"] == "duplicate_charge"
    assert data["financial_resolution"]["recommended_refund_brl"] == 126.33
    links = {e["evidence_ref"]: e for e in data["evidence"]}
    assert links[REF_ORDER]["consumed_by"] == ["order-agent"]
    assert links[REF_PAY]["consumed_by"] == ["payment-agent"]
    assert links[REF_ORPHAN]["consumed_by"] == []  # the other case's event must not count
    assert links[REF_ORPHAN]["linked"] is False
    assert data["unlinked_refs"] == [REF_ORPHAN]
    assert [t["event_type"] for t in data["timeline"]][0] == "case_received"
    assert len(data["timeline"]) == 6
    text = result.content[0].text  # meaningful text for hosts without Apps
    assert "duplicate_charge" in text and "1 unlinked" in text


@pytest.mark.parametrize("bad", ["../secrets", "..\\secrets", "l3a_mock_001", "A", ""])
async def test_review_case_rejects_bad_case_id(root: Path, bad: str) -> None:
    async with Client(build_server(root)) as client:
        result = await client.call_tool("review_case", {"case_id": bad})
    assert result.is_error


async def test_review_case_missing_output(root: Path) -> None:
    async with Client(build_server(root)) as client:
        result = await client.call_tool("review_case", {"case_id": "L3A_MOCK_050"})
    assert result.is_error


async def test_flag_case_is_idempotent_and_never_touches_outputs(root: Path) -> None:
    before = (root / "outputs" / f"{CID}.json").read_bytes()
    async with Client(build_server(root)) as client:
        first = await client.call_tool("flag_case",
                                       {"case_id": CID, "reason_code": "WRONG_REFUND_AMOUNT"})
        second = await client.call_tool("flag_case",
                                        {"case_id": CID, "reason_code": "WRONG_REFUND_AMOUNT"})
        flagged = await client.call_tool("list_flagged", {})
    assert first.structured_content["created"] is True
    assert second.structured_content["created"] is False
    lines = (root / "review" / "flags.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert flagged.structured_content["flags"][0]["reason_code"] == "WRONG_REFUND_AMOUNT"
    assert (root / "outputs" / f"{CID}.json").read_bytes() == before


@pytest.mark.parametrize("reason", ["wrong", "AB", "BAD-CODE", "1ABC"])
async def test_flag_case_rejects_bad_reason_code(root: Path, reason: str) -> None:
    async with Client(build_server(root)) as client:
        result = await client.call_tool("flag_case", {"case_id": CID, "reason_code": reason})
    assert result.is_error
    assert not (root / "review" / "flags.jsonl").exists()


async def test_list_cases(root: Path) -> None:
    async with Client(build_server(root)) as client:
        result = await client.call_tool("list_cases", {})
    cases = result.structured_content["cases"]
    assert cases == [{"case_id": CID, "primary_issue": "duplicate_charge",
                      "case_status": "action_required", "confidence": 0.9,
                      "recommended_refund_brl": 126.33, "flagged": False}]


async def test_http_app_allows_the_demo_host_origin(root: Path) -> None:
    from case_review.server import build_http_app

    app = build_http_app(root, allowed_origins=["http://localhost:8080"])
    sent: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {"type": "http", "method": "OPTIONS", "path": "/mcp", "raw_path": b"/mcp",
             "query_string": b"", "scheme": "http", "server": ("127.0.0.1", 8002),
             "client": ("127.0.0.1", 50000), "root_path": "", "http_version": "1.1",
             "headers": [(b"origin", b"http://localhost:8080"),
                         (b"access-control-request-method", b"POST"),
                         (b"access-control-request-headers", b"content-type,mcp-session-id")]}
    await app(scope, receive, send)
    headers = {k.decode(): v.decode() for k, v in sent[0]["headers"]}
    assert sent[0]["status"] == 200
    assert headers["access-control-allow-origin"] == "http://localhost:8080"
