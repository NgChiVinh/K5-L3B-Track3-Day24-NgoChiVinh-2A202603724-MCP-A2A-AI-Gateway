"""case-review: an MCP App for a human to review the agent's conclusions before submission.

Read-only over ``outputs/`` and ``traces/``; the only write is ``review/flags.jsonl``.
It never calls the Evidence Gateway and never creates or edits ``ev_...`` refs.

Run:  python -m case_review.server [--root .] [--http --port 8002]   (from ``advanced/``)
"""

from __future__ import annotations

import argparse
import json
import re
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult, TextContent

from student_agent.cases import CASE_ID_PATTERN

APP_URI = "ui://case-review/review.html"
REASON_CODE_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")
_HTML = (Path(__file__).with_name("review.html")).read_text(encoding="utf-8")
# Trace fields shown in the timeline (no attributes: nothing beyond observable events).
_TIMELINE_FIELDS = ("occurred_at", "actor", "event_type", "decision_code", "target", "tool_name")


class CaseStore:
    """File access for one repo root. Every path is built from a validated case_id."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.outputs = self.root / "outputs"
        self.trace = self.root / "traces" / "trace.jsonl"
        self.flags = self.root / "review" / "flags.jsonl"
        self._lock = threading.Lock()

    @staticmethod
    def check_case_id(case_id: str) -> str:
        if not isinstance(case_id, str) or not CASE_ID_PATTERN.fullmatch(case_id):
            raise ToolError(f"invalid case_id {case_id!r}")
        return case_id

    def output(self, case_id: str) -> dict[str, Any]:
        path = self.outputs / f"{self.check_case_id(case_id)}.json"
        if path.parent != self.outputs or not path.is_file():
            raise ToolError(f"no output for case {case_id}: run `day24 run` first")
        return json.loads(path.read_text(encoding="utf-8"))

    def events(self, case_id: str) -> list[dict[str, Any]]:
        if not self.trace.is_file():
            return []
        with self.trace.open(encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
        return [e for e in rows if e.get("case_id") == case_id]

    def case_ids(self) -> list[str]:
        return sorted(p.stem for p in self.outputs.glob("*.json")
                      if CASE_ID_PATTERN.fullmatch(p.stem))

    def read_flags(self) -> list[dict[str, Any]]:
        if not self.flags.is_file():
            return []
        with self.flags.open(encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def add_flag(self, case_id: str, reason_code: str) -> tuple[dict[str, Any], bool]:
        """Append one flag; the same (case_id, reason_code) is recorded only once."""
        with self._lock:
            for flag in self.read_flags():
                if (flag["case_id"], flag["reason_code"]) == (case_id, reason_code):
                    return flag, False
            flag = {"case_id": case_id, "reason_code": reason_code,
                    "flagged_at": datetime.now(UTC).isoformat(timespec="seconds")
                    .replace("+00:00", "Z")}
            self.flags.parent.mkdir(parents=True, exist_ok=True)
            with self.flags.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(flag, ensure_ascii=False) + "\n")
            return flag, True


def review_payload(store: CaseStore, case_id: str) -> dict[str, Any]:
    output = store.output(case_id)
    events = store.events(case_id)
    consumers: dict[str, list[str]] = {}
    tools: dict[str, list[str]] = {}
    for event in events:
        if event.get("event_type") != "tool_result_consumed":
            continue
        for ref in event.get("evidence_refs", []):
            consumers.setdefault(ref, [])
            if event["actor"] not in consumers[ref]:
                consumers[ref].append(event["actor"])
            if event.get("tool_name") and event["tool_name"] not in tools.setdefault(ref, []):
                tools[ref].append(event["tool_name"])
    evidence = [{"evidence_ref": ref, "consumed_by": consumers.get(ref, []),
                 "tool_names": tools.get(ref, []), "linked": ref in consumers}
                for ref in output.get("evidence_refs", [])]
    flags = [f for f in store.read_flags() if f["case_id"] == case_id]
    return {
        "case_id": case_id,
        "assessment": output["assessment"],
        "financial_resolution": output["financial_resolution"],
        "responsible_parties": output["root_cause_analysis"]["responsible_parties"],
        "ranked_causes": output["root_cause_analysis"]["ranked_causes"],
        "data_conflicts": output.get("data_conflicts", []),
        "resolution_actions": output.get("resolution_actions", []),
        "timeline": [{k: e.get(k) for k in _TIMELINE_FIELDS} for e in events],
        "evidence": evidence,
        "unlinked_refs": [e["evidence_ref"] for e in evidence if not e["linked"]],
        "flags": flags,
    }


def review_text(data: dict[str, Any]) -> str:
    a, money = data["assessment"], data["financial_resolution"]
    return (
        f"{data['case_id']}: {a['primary_issue']} ({a['case_status']}, confidence "
        f"{a['confidence']}), refund {money['recommended_refund_brl']} BRL in "
        f"{len(money['refund_lines'])} line(s); {len(data['evidence'])} evidence ref(s), "
        f"{len(data['unlinked_refs'])} unlinked; {len(data['data_conflicts'])} data conflict(s); "
        f"{len(data['timeline'])} trace event(s); {len(data['flags'])} flag(s)."
    )


def build_server(root: Path) -> MCPServer:
    store = CaseStore(root)
    apps = Apps()

    @apps.tool(resource_uri=APP_URI, name="review_case",
               description="Review one case: conclusion, refund lines, trace timeline and which "
               "agent consumed each cited evidence_ref. Opens the case-review UI.")
    def review_case(case_id: str) -> CallToolResult:
        data = review_payload(store, store.check_case_id(case_id))
        return CallToolResult(content=[TextContent(type="text", text=review_text(data))],
                              structured_content=data)

    @apps.tool(resource_uri=APP_URI, visibility=["app"], name="flag_case",
               description="Mark a case for human re-review (UI only). Idempotent.")
    def flag_case(case_id: str, reason_code: str) -> CallToolResult:
        store.check_case_id(case_id)
        if not isinstance(reason_code, str) or not REASON_CODE_PATTERN.fullmatch(reason_code):
            raise ToolError(f"invalid reason_code {reason_code!r}")
        store.output(case_id)  # only cases that have an output can be flagged
        flag, created = store.add_flag(case_id, reason_code)
        verb = "flagged" if created else "already flagged"
        return CallToolResult(
            content=[TextContent(type="text", text=f"{case_id} {verb} {reason_code}.")],
            structured_content={"flag": flag, "created": created})

    apps.add_html_resource(APP_URI, _HTML, name="case-review", title="Case review")
    server = MCPServer(
        "case-review", extensions=[apps],
        instructions="Read-only review of Day 24 agent outputs and traces. Use list_cases, "
        "then review_case(case_id). Flags are set by the human in the UI.")

    @server.tool(description="List reviewed cases with their conclusion and refund.")
    def list_cases() -> CallToolResult:
        flagged = {f["case_id"] for f in store.read_flags()}
        cases = []
        for case_id in store.case_ids():
            out = store.output(case_id)
            cases.append({
                "case_id": case_id,
                "primary_issue": out["assessment"]["primary_issue"],
                "case_status": out["assessment"]["case_status"],
                "confidence": out["assessment"]["confidence"],
                "recommended_refund_brl": out["financial_resolution"]["recommended_refund_brl"],
                "flagged": case_id in flagged,
            })
        return CallToolResult(
            content=[TextContent(type="text", text=f"{len(cases)} case(s) with outputs.")],
            structured_content={"cases": cases})

    @server.tool(description="List cases a human flagged for re-review.")
    def list_flagged() -> CallToolResult:
        flags = store.read_flags()
        text = "; ".join(f"{f['case_id']} {f['reason_code']}" for f in flags) or "no flags"
        return CallToolResult(content=[TextContent(type="text", text=text)],
                              structured_content={"flags": flags})

    return server


def build_http_app(root: Path, allowed_origins: list[str]) -> Any:
    """Streamable HTTP app at /mcp, with CORS so a browser host (other port) can connect."""
    from starlette.middleware.cors import CORSMiddleware

    app = build_server(root).streamable_http_app()
    return CORSMiddleware(
        app, allow_origins=allowed_origins, allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"], expose_headers=["mcp-session-id", "mcp-protocol-version"])


def main() -> None:
    parser = argparse.ArgumentParser(description="case-review MCP App server")
    parser.add_argument("--root", default=".", help="repo root holding outputs/ and traces/")
    parser.add_argument("--http", action="store_true", help="serve Streamable HTTP, not stdio")
    parser.add_argument("--port", type=int, default=8002)
    parser.add_argument("--allow-origin", action="append", default=None,
                        help="browser origin allowed by CORS (default http://localhost:8080)")
    args = parser.parse_args()
    if args.http:
        import uvicorn

        origins = args.allow_origin or ["http://localhost:8080"]
        uvicorn.run(build_http_app(Path(args.root), origins), host="127.0.0.1", port=args.port)
    else:
        build_server(Path(args.root)).run()


if __name__ == "__main__":
    main()
