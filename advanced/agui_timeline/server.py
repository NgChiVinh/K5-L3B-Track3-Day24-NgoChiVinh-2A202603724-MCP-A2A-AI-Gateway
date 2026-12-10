"""HTTP side of the AG-UI demo: one SSE endpoint plus the static page.

    python advanced/agui_timeline/server.py --root .        # needs `day24 mock-server` running

- GET  /       -> static/index.html (two panes: timeline + chat)
- GET  /cases  -> case ids only (no customer messages are sent to the browser)
- POST /agui   -> RunAgentInput in, AG-UI events out as `text/event-stream`
The trace of these runs goes to traces/agui-trace.jsonl, never to the graded traces/trace.jsonl.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import AsyncIterator
from pathlib import Path

from ag_ui.core import RunAgentInput
from ag_ui.encoder import EventEncoder
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route

if __package__ in (None, ""):  # run as a script: make `agui_timeline` importable
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agui_timeline.agent import Investigator  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"


def build_app(investigator: Investigator, static_dir: Path = STATIC) -> Starlette:
    page = (static_dir / "index.html").read_text(encoding="utf-8")

    async def index(_: Request) -> Response:
        return HTMLResponse(page)

    async def cases(_: Request) -> Response:
        return JSONResponse({"case_ids": sorted(investigator.cases)})

    async def agui(request: Request) -> Response:
        try:
            payload = RunAgentInput.model_validate(await request.json())
        except (ValueError, ValidationError) as exc:
            return JSONResponse({"error": "invalid RunAgentInput", "detail": str(exc)[:500]},
                                status_code=422)
        encoder = EventEncoder(accept=request.headers.get("accept"))

        async def stream() -> AsyncIterator[str]:
            async for event in investigator.run(payload):
                yield encoder.encode(event)

        return StreamingResponse(stream(), media_type=encoder.get_content_type(),
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return Starlette(routes=[Route("/", index), Route("/cases", cases),
                             Route("/agui", agui, methods=["POST"])])


def mcp_investigator(root: Path) -> Investigator:
    """Investigator over the real MCP Evidence Gateway configured in <root>/.env."""
    from student_agent.cases import load_case_set
    from student_agent.config import Settings
    from student_agent.contracts import Contracts
    from student_agent.mcp_gateway import connect_gateway

    root = root.resolve()
    settings = Settings.load(root)
    contracts = Contracts(root / "contracts" / "schemas")

    def source():  # a fresh MCP session per investigation
        return connect_gateway(settings.mcp_endpoint, settings.team_api_key, contracts)

    return Investigator(load_case_set(root).cases, source,
                        trace_path=root / "traces" / "agui-trace.jsonl")


def main() -> None:
    import uvicorn

    parser = argparse.ArgumentParser(description="AG-UI investigation timeline")
    parser.add_argument("--root", default=".", help="lab root (has .env, case-set.json)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args()
    app = build_app(mcp_investigator(Path(args.root)))
    print(f"AG-UI timeline on http://{args.host}:{args.port}/  (trace: traces/agui-trace.jsonl)")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
