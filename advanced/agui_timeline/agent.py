"""AG-UI agent: run the student's own ``solve_case`` and stream what happens as AG-UI events.

``solve_case`` is not modified. It receives an ``ObservingGateway`` (same call / try_call as
``ResilientGateway``) and an ``ObservingTrace`` (writes the trace file like ``TraceWriter``); both
push AG-UI events into a queue that ``Investigator.run`` yields from.

- each MCP call    -> TOOL_CALL_START / ARGS / END / RESULT (RESULT = summary, never the data)
- task_assigned    -> STEP_STARTED(stepName=agent); handoff / verification -> STEP_FINISHED
- each trace event -> STATE_DELTA add /timeline/-
- final output     -> STATE_DELTA replace /output, /status + one summary text message
Follow-up questions in the same threadId are answered from that output only (rules, no LLM).
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

from ag_ui.core import (
    BaseEvent,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateDeltaEvent,
    StateSnapshotEvent,
    StepFinishedEvent,
    StepStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)

import student_agent
from student_agent.cases import CASE_ID_PATTERN
from student_agent.contracts import Contracts
from student_agent.fallback import emit_fallback_trace, insufficient_evidence_output
from student_agent.resilience import (
    EvidenceSource,
    GatewayError,
    ResilientGateway,
    ToolOutcome,
    idempotency_key,
)
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case

Solver = Callable[[dict[str, Any], Any, Any], Awaitable[dict[str, Any]]]
SourceFactory = Callable[[], AbstractAsyncContextManager[EvidenceSource]]
SCHEMAS = Path(student_agent.__file__).resolve().parents[2] / "contracts" / "schemas"
_CASE_TOKEN = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
_TIMELINE_FIELDS = ("occurred_at", "actor", "event_type", "target", "decision_code", "tool_name")
_DONE = object()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


# --- JSON Patch (the subset this app emits; the frontend has the same code in JS) --------

def apply_patch(state: dict[str, Any], operations: list[dict[str, Any]]) -> dict[str, Any]:
    """Apply RFC 6902 add / replace / remove operations; returns a new document."""
    doc = copy.deepcopy(state)
    for op in operations:
        parts = [p.replace("~1", "/").replace("~0", "~") for p in op["path"].split("/")[1:]]
        parent: Any = doc
        for part in parts[:-1]:
            parent = parent[int(part)] if isinstance(parent, list) else parent[part]
        last = parts[-1]
        if isinstance(parent, list):
            if op["op"] == "add":
                parent.insert(len(parent) if last == "-" else int(last), op["value"])
            elif op["op"] == "replace":
                parent[int(last)] = op["value"]
            elif op["op"] == "remove":
                del parent[int(last)]
        elif op["op"] in ("add", "replace"):
            parent[last] = op["value"]
        elif op["op"] == "remove":
            del parent[last]
    return doc


# --- observers ---------------------------------------------------------------------------

class ObservingGateway:
    """Same interface as ResilientGateway; reports every logical MCP call as AG-UI tool calls."""

    def __init__(self, inner: ResilientGateway, queue: asyncio.Queue[Any]) -> None:
        self._inner = inner
        self._queue = queue
        self.stats = inner.stats

    async def list_tools(self) -> list[str]:
        return await self._inner.list_tools()

    def forget_case(self, case_id: str) -> None:
        self._inner.forget_case(case_id)

    def _stats(self) -> dict[str, int]:
        s = self._inner.stats
        return {"requests": s.requests, "server_calls": s.server_calls, "retries": s.retries,
                "cache_hits": s.cache_hits, "failures": sum(s.failures.values())}

    async def call(self, tool_name: str, *, case_id: str, **arguments: str) -> dict[str, Any]:
        call_id = _id("call")
        put = self._queue.put_nowait
        put(ToolCallStartEvent(tool_call_id=call_id, tool_call_name=tool_name))
        put(ToolCallArgsEvent(tool_call_id=call_id,
                              delta=json.dumps({"case_id": case_id, **arguments})))
        put(ToolCallEndEvent(tool_call_id=call_id))
        before = self._stats()
        try:
            evidence = await self._inner.call(tool_name, case_id=case_id, **arguments)
        except GatewayError as exc:
            summary: dict[str, Any] = {"error": str(exc.kind)}
            raise
        else:
            summary = {"evidence_ref": evidence["evidence_ref"], "domain": evidence["domain"],
                       "found": evidence["data"].get("found", True) is not False}
            return evidence
        finally:
            after = self._stats()
            summary.update(attempts=after["server_calls"] - before["server_calls"],
                           retries=after["retries"] - before["retries"],
                           cached=after["cache_hits"] > before["cache_hits"])
            put(ToolCallResultEvent(message_id=_id("msg"), tool_call_id=call_id, role="tool",
                                    content=json.dumps(summary)))
            put(StateDeltaEvent(delta=[{"op": "replace", "path": "/stats", "value": after}]))

    async def try_call(self, tool_name: str, *, case_id: str, **arguments: str) -> ToolOutcome:
        key = idempotency_key(case_id, tool_name, arguments)
        try:
            evidence = await self.call(tool_name, case_id=case_id, **arguments)
        except GatewayError as exc:
            return ToolOutcome(False, None, exc.kind, str(exc), key)
        return ToolOutcome(True, evidence, None, None, key)


class ObservingTrace:
    """Writes the trace like TraceWriter, and turns each event into STEP_* / STATE_DELTA."""

    def __init__(self, inner: TraceWriter, queue: asyncio.Queue[Any]) -> None:
        self._inner = inner
        self._queue = queue
        self.open_steps: list[str] = []

    def emit(self, **kwargs: Any) -> dict[str, Any]:
        event = self._inner.emit(**kwargs)
        kind, actor, target = event["event_type"], event["actor"], event.get("target")
        if kind == "task_assigned" and target:
            self.open_steps.append(target)
            self._queue.put_nowait(StepStartedEvent(step_name=target))
        elif kind in ("handoff", "verification_completed") and actor in self.open_steps:
            self.close_steps(until=actor)
        item = {k: event.get(k) for k in _TIMELINE_FIELDS}
        self._queue.put_nowait(StateDeltaEvent(
            delta=[{"op": "add", "path": "/timeline/-", "value": item}]))
        return event

    def close_steps(self, until: str | None = None) -> None:
        """Finish open steps, innermost first (all of them when ``until`` is None)."""
        while self.open_steps:
            name = self.open_steps.pop()
            self._queue.put_nowait(StepFinishedEvent(step_name=name))
            if name == until:
                return


# --- answers from an existing output --------------------------------------------------------

def summarize(output: dict[str, Any]) -> str:
    a, money = output["assessment"], output["financial_resolution"]
    parties = ", ".join(p["party_type"] + (f" {p['party_id']}" if p["party_id"] else "")
                        for p in output["root_cause_analysis"]["responsible_parties"]) or "không có"
    return (f"{output['case_id']}: {a['primary_issue']} ({a['case_status']}, confidence "
            f"{a['confidence']}). Hoàn {money['recommended_refund_brl']:.2f} BRL. Bên chịu trách "
            f"nhiệm: {parties}. {len(output['evidence_refs'])} evidence ref. Hỏi tiếp: hoàn bao "
            "nhiêu? ai chịu trách nhiệm? bằng chứng nào? xung đột dữ liệu?")


def answer_question(question: str, output: dict[str, Any] | None) -> str:
    """Rule-based answer that only reads the output of this thread."""
    if output is None:
        return ("Chưa có kết quả điều tra trong cuộc trò chuyện này. Hãy chọn một case_id "
                "(ví dụ L3A_MOCK_001) để điều tra trước.")
    q = question.lower()
    money = output["financial_resolution"]
    if any(w in q for w in ("hoàn", "refund", "bao nhiêu", "how much", "tiền", "brl")):
        lines = "; ".join(f"{line['reason_code']} {line['amount_brl']:.2f} BRL "
                          f"(entity {line['entity_id']})" for line in money["refund_lines"])
        return (f"Đề xuất hoàn {money['recommended_refund_brl']:.2f} BRL"
                + (f": {lines}." if lines else " (không có dòng hoàn tiền)."))
    if any(w in q for w in ("trách nhiệm", "responsible", "ai ", "who", "lỗi của")):
        parties = output["root_cause_analysis"]["responsible_parties"]
        if not parties:
            return "Output không gán bên chịu trách nhiệm (không có lỗi cần quy trách nhiệm)."
        return "Bên chịu trách nhiệm: " + ", ".join(
            p["party_type"] + (f" ({p['party_id']})" if p["party_id"] else "") for p in parties)
    if any(w in q for w in ("bằng chứng", "evidence", "ref", "chứng minh")):
        return "Evidence được trích dẫn: " + ", ".join(output["evidence_refs"])
    if any(w in q for w in ("xung đột", "conflict", "lệch")):
        conflicts = output["data_conflicts"]
        if not conflicts:
            return "Không có xung đột nguồn dữ liệu."
        return "; ".join(f"{c['field']}: {' vs '.join(c['sources'])}, chọn {c['selected_source']} "
                         f"({c['resolution_code']})" for c in conflicts)
    if any(w in q for w in ("hành động", "action", "làm gì", "next")):
        return "Hành động: " + ", ".join(output["resolution_actions"])
    return summarize(output)


# --- the agent -----------------------------------------------------------------------------

class Investigator:
    def __init__(self, cases: dict[str, dict[str, Any]], source_factory: SourceFactory, *,
                 trace_path: Path, solver: Solver = solve_case,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self.cases = cases
        self.source_factory = source_factory
        self.solver = solver
        self.sleep = sleep
        self.contracts = Contracts(SCHEMAS)
        self.trace_path = trace_path
        self.outputs: dict[str, dict[str, Any]] = {}  # threadId -> last output

    def _case_id(self, payload: RunAgentInput) -> str | None:
        props = payload.forwarded_props if isinstance(payload.forwarded_props, dict) else {}
        if props.get("case_id"):
            return str(props["case_id"])
        text = self._last_user_text(payload)
        match = _CASE_TOKEN.search(text)
        return match.group(0) if match else None

    @staticmethod
    def _last_user_text(payload: RunAgentInput) -> str:
        for message in reversed(payload.messages):
            if message.role == "user" and isinstance(message.content, str):
                return message.content
        return ""

    async def run(self, payload: RunAgentInput) -> AsyncIterator[BaseEvent]:
        thread, run = payload.thread_id, payload.run_id
        yield RunStartedEvent(thread_id=thread, run_id=run)
        case_id = self._case_id(payload)
        if case_id is None:
            answer = answer_question(self._last_user_text(payload), self.outputs.get(thread))
            for event in _text(answer):
                yield event
            yield RunFinishedEvent(thread_id=thread, run_id=run)
            return
        if not CASE_ID_PATTERN.fullmatch(case_id) or case_id not in self.cases:
            yield RunErrorEvent(message=f"unknown case_id {case_id!r}", code="UNKNOWN_CASE")
            return
        async for event in self._investigate(thread, run, case_id):
            yield event

    async def _investigate(self, thread: str, run: str, case_id: str) -> AsyncIterator[BaseEvent]:
        yield StateSnapshotEvent(snapshot={
            "case_id": case_id, "status": "running", "timeline": [], "output": None,
            "stats": {"requests": 0, "server_calls": 0, "retries": 0, "cache_hits": 0,
                      "failures": 0}})
        queue: asyncio.Queue[Any] = asyncio.Queue()
        task = asyncio.create_task(self._solve(case_id, queue))
        try:
            while True:
                item = await queue.get()
                if item is _DONE:
                    break
                if isinstance(item, BaseException):
                    yield StateDeltaEvent(delta=[{"op": "replace", "path": "/status",
                                                  "value": "error"}])
                    yield RunErrorEvent(message=f"{type(item).__name__}: {item}",
                                        code="SOLVER_ERROR")
                    return
                yield item
            output = await task
            self.outputs[thread] = output
            yield StateDeltaEvent(delta=[{"op": "replace", "path": "/output", "value": output},
                                         {"op": "replace", "path": "/status", "value": "done"}])
            for event in _text(summarize(output)):
                yield event
            yield RunFinishedEvent(thread_id=thread, run_id=run)
        finally:
            if not task.done():  # client went away: stop the investigation, nothing half-written
                task.cancel()

    async def _solve(self, case_id: str, queue: asyncio.Queue[Any]) -> dict[str, Any] | None:
        trace = ObservingTrace(TraceWriter(self.trace_path, self.contracts), queue)
        try:
            async with self.source_factory() as source:
                gateway = ObservingGateway(ResilientGateway(source, sleep=self.sleep), queue)
                trace.emit(case_id=case_id, event_type="case_received", actor="coordinator")
                try:
                    output = await self.solver(self.cases[case_id], gateway, trace)
                except GatewayError as exc:  # same policy as the CLI: degrade, never guess
                    trace.close_steps()
                    output = insufficient_evidence_output(case_id, reason=f"TOOL_{exc.kind}")
                    emit_fallback_trace(trace, case_id, f"TOOL_{exc.kind}")  # type: ignore[arg-type]
                finally:
                    gateway.forget_case(case_id)
                self.contracts.validate_output(output, f"output {case_id}")
                trace.close_steps()
                trace.emit(case_id=case_id, event_type="case_finalized", actor="coordinator")
        except Exception as exc:  # solver bug (NotImplementedError, ...): becomes RUN_ERROR
            trace.close_steps()
            queue.put_nowait(exc)
            return None
        queue.put_nowait(_DONE)
        return output


def _text(content: str) -> list[BaseEvent]:
    message_id = _id("msg")
    chunks = [content[i:i + 120] for i in range(0, len(content), 120)] or [" "]
    return [TextMessageStartEvent(message_id=message_id, role="assistant"),
            *[TextMessageContentEvent(message_id=message_id, delta=c) for c in chunks],
            TextMessageEndEvent(message_id=message_id)]
