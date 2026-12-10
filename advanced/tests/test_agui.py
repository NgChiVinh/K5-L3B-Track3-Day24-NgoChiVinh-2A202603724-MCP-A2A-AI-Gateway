"""AG-UI investigation stream: event order, state replay, chat from output, errors."""

from __future__ import annotations

import itertools
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import pytest
from ag_ui.core import RunAgentInput
from agui_timeline.agent import Investigator, apply_patch

pytestmark = pytest.mark.anyio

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
        {"payment_reference": "pay_1", "authorization_id": "auth_1", "payment_sequential": 1,
         "payment_value": 126.33, "status": "captured"},
        {"payment_reference": "pay_2", "authorization_id": "auth_1", "payment_sequential": 2,
         "payment_value": 126.33, "status": "captured"}]},
    "get_shipment": {"order_id": OID, "shipment_id": "shp_1", "carrier_id": "carrier_x",
                     "handed_to_carrier_at": "2017-12-29 17:29:03",
                     "estimated_delivery_date": "2018-01-29 00:00:00",
                     "delivered_at": "2018-01-10 20:35:28", "status": "delivered"},
    "get_refunds": {"order_id": OID, "found": True, "refunds": []},
}
CASES = {CID: {"case_id": CID, "channel": "chat", "received_at": "2018-01-20T10:00:00Z",
               "customer_id": "c1", "referenced_order_ids": [OID],
               "customer_message": f"I see the same charge twice for order {OID}."}}
REQUIRED = {"case_received", "task_assigned", "handoff", "verification_completed",
            "case_finalized"}


class FakeSource:
    def __init__(self, flaky: dict[str, int] | None = None) -> None:
        self.flaky = dict(flaky or {})  # tool -> number of 503s before success
        self._ids = itertools.count(1)

    async def list_tools(self) -> list[str]:
        return sorted(DOMAINS)

    async def call(self, tool_name: str, *, case_id: str, **arguments: str) -> dict[str, Any]:
        if self.flaky.get(tool_name, 0) > 0:
            self.flaky[tool_name] -= 1
            raise RuntimeError("503 service unavailable, try again")
        data = ({"topic": arguments["topic"]} if tool_name == "get_policy"
                else DATA[tool_name])
        return {"schema_version": "day24-mcp-evidence-v1",
                "evidence_ref": f"ev_MOCK_{next(self._ids):024d}",
                "result_hash": "sha256:" + "0" * 64, "domain": DOMAINS[tool_name], "data": data}


def make_investigator(tmp_path: Path, *, flaky=None, solver=None) -> Investigator:
    @asynccontextmanager
    async def source():
        yield FakeSource(flaky)

    async def no_sleep(_: float) -> None:
        return None

    kwargs = {"solver": solver} if solver else {}
    return Investigator(CASES, source, trace_path=tmp_path / "agui-trace.jsonl",
                        sleep=no_sleep, **kwargs)


def run_input(text: str, thread: str = "thread-1", run: str = "run-1", **props) -> RunAgentInput:
    return RunAgentInput.model_validate({
        "threadId": thread, "runId": run, "state": {}, "tools": [], "context": [],
        "messages": [{"id": f"m-{run}", "role": "user", "content": text}],
        "forwardedProps": props})


async def collect(investigator: Investigator, payload: RunAgentInput) -> list[dict]:
    return [event.model_dump(mode="json", by_alias=True, exclude_none=True)
            async for event in investigator.run(payload)]


def check_order_rules(events: list[dict]) -> None:
    types = [e["type"] for e in events]
    assert types[0] == "RUN_STARTED"
    assert types[-1] in ("RUN_FINISHED", "RUN_ERROR")
    assert types.count("RUN_FINISHED") + types.count("RUN_ERROR") == 1
    open_messages: set[str] = set()
    calls: dict[str, list[str]] = {}
    steps: list[str] = []
    for e in events:
        t = e["type"]
        if t == "TEXT_MESSAGE_START":
            open_messages.add(e["messageId"])
        elif t == "TEXT_MESSAGE_CONTENT":
            assert e["messageId"] in open_messages and e["delta"]
        elif t == "TEXT_MESSAGE_END":
            open_messages.remove(e["messageId"])
        elif t.startswith("TOOL_CALL_"):
            calls.setdefault(e["toolCallId"], []).append(t)
        elif t == "STEP_STARTED":
            steps.append(e["stepName"])
        elif t == "STEP_FINISHED":
            assert steps and steps[-1] == e["stepName"]
            steps.pop()
    assert not open_messages and not steps
    for seq in calls.values():
        assert seq == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"]


def replay_state(events: list[dict]) -> dict:
    state: dict = {}
    for e in events:
        if e["type"] == "STATE_SNAPSHOT":
            state = json.loads(json.dumps(e["snapshot"]))
        elif e["type"] == "STATE_DELTA":
            state = apply_patch(state, e["delta"])
    return state


def text_of(events: list[dict]) -> str:
    return "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")


async def test_investigation_follows_order_rules(tmp_path: Path) -> None:
    events = await collect(make_investigator(tmp_path), run_input(f"Investigate {CID}"))
    check_order_rules(events)
    assert events[-1]["type"] == "RUN_FINISHED"
    assert sum(e["type"] == "TOOL_CALL_START" for e in events) >= 5
    assert "duplicate_charge" in text_of(events)


async def test_state_replay_reaches_done(tmp_path: Path) -> None:
    events = await collect(make_investigator(tmp_path), run_input("", case_id=CID))
    state = replay_state(events)
    assert state["status"] == "done"
    assert state["output"]["case_id"] == CID
    assert {item["event_type"] for item in state["timeline"]} >= REQUIRED


async def test_tool_result_is_a_summary_and_shows_retries(tmp_path: Path) -> None:
    events = await collect(make_investigator(tmp_path, flaky={"get_payments": 2}),
                           run_input(f"Investigate {CID}"))
    check_order_rules(events)
    results = {}
    names = {e["toolCallId"]: e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"}
    for e in events:
        if e["type"] == "TOOL_CALL_RESULT":
            results[names[e["toolCallId"]]] = json.loads(e["content"])
    assert set(results["get_payments"]) <= {"evidence_ref", "domain", "found", "attempts",
                                            "retries", "cached", "error"}
    assert results["get_payments"]["retries"] == 2
    assert results["get_order"]["retries"] == 0
    assert replay_state(events)["status"] == "done"


async def test_trace_goes_to_separate_file(tmp_path: Path) -> None:
    await collect(make_investigator(tmp_path), run_input(f"Investigate {CID}"))
    lines = (tmp_path / "agui-trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert {json.loads(line)["event_type"] for line in lines} >= REQUIRED


async def test_follow_up_question_uses_output_of_same_thread(tmp_path: Path) -> None:
    investigator = make_investigator(tmp_path)
    await collect(investigator, run_input(f"Investigate {CID}", run="run-1"))
    refund = await collect(investigator, run_input("hoàn bao nhiêu?", run="run-2"))
    check_order_rules(refund)
    assert "126.33" in text_of(refund)
    assert not any(e["type"].startswith("TOOL_CALL") for e in refund)  # no new MCP calls
    who = await collect(investigator, run_input("Ai chịu trách nhiệm?", run="run-3"))
    assert "payment_provider" in text_of(who)
    proof = await collect(investigator, run_input("bằng chứng nào?", run="run-4"))
    assert "ev_MOCK_" in text_of(proof)
    other = await collect(investigator, run_input("hoàn bao nhiêu?", thread="t2", run="run-5"))
    assert "126.33" not in text_of(other)  # another thread has no output yet


async def test_solver_error_ends_with_run_error(tmp_path: Path) -> None:
    async def broken(case, gateway, trace):
        raise NotImplementedError("Implement the L3A multi-agent workflow in solve_case()")

    events = await collect(make_investigator(tmp_path, solver=broken),
                           run_input(f"Investigate {CID}"))
    check_order_rules(events)
    assert events[-1]["type"] == "RUN_ERROR"
    assert "NotImplementedError" in events[-1]["message"]


async def test_unknown_case_is_run_error(tmp_path: Path) -> None:
    events = await collect(make_investigator(tmp_path), run_input("Investigate L3A_MOCK_999"))
    assert events[0]["type"] == "RUN_STARTED" and events[-1]["type"] == "RUN_ERROR"


def test_apply_patch_add_replace() -> None:
    state = {"timeline": [], "output": None, "status": "running"}
    state = apply_patch(state, [{"op": "add", "path": "/timeline/-", "value": {"a": 1}},
                                {"op": "replace", "path": "/status", "value": "done"}])
    assert state == {"timeline": [{"a": 1}], "output": None, "status": "done"}


async def _asgi(app, method: str, path: str, body: bytes = b"",
                disconnect_after: float | None = None) -> tuple[int, dict, bytes]:
    sent: list[dict] = []
    chunks = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive() -> dict:  # client stays connected, or closes the tab after N seconds
        if chunks:
            return chunks.pop(0)
        if disconnect_after is None:
            await anyio.sleep_forever()
        await anyio.sleep(disconnect_after)
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        sent.append(message)

    scope = {"type": "http", "method": method, "path": path, "raw_path": path.encode(),
             "query_string": b"", "scheme": "http", "server": ("127.0.0.1", 8090),
             "client": ("127.0.0.1", 50000), "root_path": "", "http_version": "1.1",
             "headers": [(b"content-type", b"application/json")]}
    await app(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    headers = {k.decode(): v.decode() for k, v in start["headers"]}
    return start["status"], headers, b"".join(m.get("body", b"") for m in sent
                                             if m["type"] == "http.response.body")


async def test_http_endpoint_streams_sse(tmp_path: Path) -> None:
    from agui_timeline.server import build_app

    app = build_app(make_investigator(tmp_path))
    payload = run_input(f"Investigate {CID}").model_dump(mode="json", by_alias=True)
    status, headers, body = await _asgi(app, "POST", "/agui", json.dumps(payload).encode())
    assert status == 200 and headers["content-type"].startswith("text/event-stream")
    frames = [json.loads(chunk[len("data: "):]) for chunk in body.decode().split("\n\n") if chunk]
    check_order_rules(frames)
    assert frames[-1]["type"] == "RUN_FINISHED"
    status, _, page = await _asgi(app, "GET", "/")
    assert status == 200 and b"ReadableStream" in page and b"innerHTML" not in page


async def test_client_disconnect_cancels_the_investigation(tmp_path: Path) -> None:
    from agui_timeline.server import build_app

    started, cancelled = anyio.Event(), anyio.Event()

    async def slow(case, gateway, trace):
        started.set()
        try:
            await anyio.sleep_forever()
        finally:
            cancelled.set()

    app = build_app(make_investigator(tmp_path, solver=slow))
    payload = run_input(f"Investigate {CID}").model_dump(mode="json", by_alias=True)
    with anyio.fail_after(5):
        await _asgi(app, "POST", "/agui", json.dumps(payload).encode(), disconnect_after=0.2)
        await started.wait()
        await cancelled.wait()
