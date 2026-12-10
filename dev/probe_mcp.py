"""Dev-only probe: fetch evidence data through the MCP gateway to learn field names and policies.

Usage (mock server running):  python dev/probe_mcp.py OUT.json [CASE_ID ...]
With no case ids, every case is probed. Evidence refs are dropped; only `data` is kept.
Not part of the graded workflow: solve_case never reads this output.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from student_agent.cases import load_case_set
from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway

ORDER_TOOLS = ("get_order", "get_order_items", "get_payments", "get_shipment", "get_refunds")
POLICY_TOPICS = ("refund", "late_delivery", "refund_sla", "payments", "data_sources")


async def probe(out: Path, wanted: list[str]) -> None:
    root = Path.cwd()
    settings = Settings.load(root)
    case_set = load_case_set(root)
    contracts = Contracts(root / "contracts" / "schemas")
    case_ids = wanted or list(case_set.case_ids)
    result: dict = {"policies": {}, "cases": {}}
    async with connect_gateway(settings.mcp_endpoint, settings.team_api_key, contracts) as gw:
        first = case_ids[0]
        for topic in POLICY_TOPICS:
            result["policies"][topic] = (await gw.call("get_policy", case_id=first, topic=topic))[
                "data"
            ]
        for cid in case_ids:
            case = case_set.cases[cid]
            entry: dict = {"input": case, "tools": {}}
            for oid in case.get("referenced_order_ids", []):
                for tool in ORDER_TOOLS:
                    try:
                        entry["tools"][f"{tool}:{oid}"] = (
                            await gw.call(tool, case_id=cid, order_id=oid)
                        )["data"]
                    except Exception as exc:  # noqa: BLE001 - probe records every failure
                        entry["tools"][f"{tool}:{oid}"] = {"error": str(exc)}
            result["cases"][cid] = entry
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {out} ({len(case_ids)} cases)")


if __name__ == "__main__":
    asyncio.run(probe(Path(sys.argv[1]), sys.argv[2:]))
