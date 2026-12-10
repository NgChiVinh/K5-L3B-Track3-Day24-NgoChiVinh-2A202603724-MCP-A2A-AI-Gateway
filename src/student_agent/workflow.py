"""Multi-agent workflow for one complaint case.

Coordinator -> order / payment / shipment / refund agents -> policy agent -> verifier.
Every agent gets data only through ``gateway`` (MCP) and leaves observable trace events:
``task_assigned`` (coordinator gives work) -> ``tool_result_consumed`` (agent uses evidence)
-> ``handoff`` (agent returns to coordinator) ... -> ``verification_completed`` (verifier).
Business rules live in ``rules.py``; reading the message lives in ``claims.py``.
"""

from __future__ import annotations

import copy
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .claims import ClaimHint, parse_claim
from .resilience import ResilientGateway
from .rules import CONF_INSUFFICIENT, Bundle, Decision, decide, required_policy_topics
from .trace import TraceWriter

COORDINATOR = "coordinator"
VERIFIER = "verifier"


class CaseContext:
    """Per-case state: which evidence each agent consumed. Never shared between cases."""

    def __init__(self, case_id: str, gateway: ResilientGateway, trace: TraceWriter) -> None:
        self.case_id = case_id
        self.gateway = gateway
        self.trace = trace
        self.refs: dict[str, list[str]] = {}  # "order" / "item" / ... / "policy:<topic>"
        self.consumed: set[str] = set()

    def assign(self, agent: str, code: str) -> None:
        self.trace.emit(case_id=self.case_id, event_type="task_assigned", actor=COORDINATOR,
                        target=agent, decision_code=code)

    def handoff(self, agent: str, code: str, **attributes: str | int | float | bool) -> None:
        self.trace.emit(case_id=self.case_id, event_type="handoff", actor=agent,
                        target=COORDINATOR, decision_code=code, attributes=attributes or None)

    async def fetch(self, agent: str, tool: str, *, required: bool = False,
                    key: str | None = None, **args: str) -> dict[str, Any] | None:
        """Call one MCP tool for this case; ``None`` when a non-required source failed.

        ``required`` sources use ``gateway.call``: if they stay down, GatewayError reaches the
        CLI, which writes the insufficient_evidence fallback. Other sources use ``try_call`` so
        the case can be downgraded instead of guessed.
        """
        if required:
            evidence = await self.gateway.call(tool, case_id=self.case_id, **args)
        else:
            outcome = await self.gateway.try_call(tool, case_id=self.case_id, **args)
            if not outcome.ok or outcome.evidence is None:
                return None
            evidence = outcome.evidence
        ref = evidence["evidence_ref"]
        self.refs.setdefault(key or evidence["domain"], []).append(ref)
        self.consumed.add(ref)
        self.trace.emit(case_id=self.case_id, event_type="tool_result_consumed", actor=agent,
                        tool_name=tool, evidence_refs=[ref])
        return evidence["data"]


def _rows(data: dict[str, Any] | None, key: str) -> list[dict[str, Any]] | None:
    return None if data is None else list(data.get(key, []))


# --- specialist agents -----------------------------------------------------------------

async def order_agent(ctx: CaseContext, order_id: str) -> tuple[dict | None, list | None]:
    ctx.assign("order-agent", "LOOKUP_ORDER")
    order = await ctx.fetch("order-agent", "get_order", required=True, order_id=order_id)
    if order is None or order.get("found", True) is False:
        ctx.handoff("order-agent", "ORDER_NOT_FOUND")
        return order, []
    items = _rows(await ctx.fetch("order-agent", "get_order_items", order_id=order_id), "items")
    ctx.handoff("order-agent", "ORDER_FOUND" if items is not None else "ITEMS_UNAVAILABLE",
                item_count=len(items or []))
    return order, items


async def payment_agent(ctx: CaseContext, order_id: str) -> list | None:
    ctx.assign("payment-agent", "CHECK_PAYMENTS")
    payments = _rows(await ctx.fetch("payment-agent", "get_payments", order_id=order_id),
                     "payments")
    ctx.handoff("payment-agent",
                "PAYMENTS_CHECKED" if payments is not None else "PAYMENTS_UNAVAILABLE",
                capture_count=len(payments or []))
    return payments


async def shipment_agent(ctx: CaseContext, order_id: str) -> dict | None:
    ctx.assign("shipment-agent", "CHECK_SHIPMENT")
    shipment = await ctx.fetch("shipment-agent", "get_shipment", order_id=order_id)
    if shipment is None:
        code = "SHIPMENT_UNAVAILABLE"
    else:
        code = "SHIPMENT_FOUND" if shipment.get("found", True) else "NO_SHIPMENT"
    ctx.handoff("shipment-agent", code)
    return shipment


async def refund_agent(ctx: CaseContext, order_id: str) -> list | None:
    ctx.assign("refund-agent", "CHECK_REFUNDS")
    refunds = _rows(await ctx.fetch("refund-agent", "get_refunds", order_id=order_id), "refunds")
    ctx.handoff("refund-agent", "REFUNDS_CHECKED" if refunds is not None else
                "REFUNDS_UNAVAILABLE", refund_count=len(refunds or []))
    return refunds


async def policy_agent(ctx: CaseContext, topics: list[str]) -> dict[str, dict[str, Any]]:
    if not topics:
        return {}
    ctx.assign("policy-agent", "LOOKUP_POLICY")
    policies: dict[str, dict[str, Any]] = {}
    for topic in topics:
        data = await ctx.fetch("policy-agent", "get_policy", key=f"policy:{topic}", topic=topic)
        if data is None:
            continue
        policies[topic] = data
        ctx.trace.emit(case_id=ctx.case_id, event_type="policy_decided", actor="policy-agent",
                       decision_code=f"APPLY_{topic.upper()}",
                       evidence_refs=ctx.refs[f"policy:{topic}"][-1:])
    ctx.handoff("policy-agent", "POLICY_READY" if len(policies) == len(topics)
                else "POLICY_UNAVAILABLE", topics=len(policies))
    return policies


# --- output and verifier ---------------------------------------------------------------

def build_output(case_id: str, decision: Decision, ctx: CaseContext) -> dict[str, Any]:
    keys = decision.domains + [f"policy:{t}" for t in decision.policy_topics]
    refs = list(dict.fromkeys(ref for k in keys for ref in ctx.refs.get(k, [])))
    lines = decision.refund_lines
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": case_id,
        "assessment": {"primary_issue": decision.primary_issue,
                       "case_status": decision.case_status,
                       "confidence": decision.confidence},
        "affected_entities": decision.entities,
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": c, "rank": i}
                              for i, c in enumerate(decision.cause_codes, start=1)],
            "responsible_parties": decision.responsible,
        },
        "evidence_refs": refs,
        "data_conflicts": decision.data_conflicts,
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": round(sum(line["amount_brl"] for line in lines), 2),
            "refund_lines": lines,
        },
        "resolution_actions": decision.actions,
    }


def _problems(output: dict[str, Any], consumed: set[str]) -> list[str]:
    assessment, money = output["assessment"], output["financial_resolution"]
    lines_total = round(sum(line["amount_brl"] for line in money["refund_lines"]), 2)
    refund = money["recommended_refund_brl"]
    sellers = set(output["affected_entities"]["seller_ids"])
    problems = []
    if not output["evidence_refs"]:
        problems.append("NO_EVIDENCE")
    if any(ref not in consumed for ref in output["evidence_refs"]):
        problems.append("UNCONSUMED_REF")
    if abs(lines_total - refund) > 0.005:
        problems.append("REFUND_TOTAL_MISMATCH")
    if assessment["case_status"] == "no_action" and refund > 0:
        problems.append("NO_ACTION_WITH_REFUND")
    if assessment["case_status"] == "action_required" and not output["resolution_actions"]:
        problems.append("ACTION_WITHOUT_STEPS")
    if assessment["primary_issue"] == "insufficient_evidence" and (
            refund > 0 or assessment["confidence"] > CONF_INSUFFICIENT):
        problems.append("INSUFFICIENT_BUT_CONFIDENT")
    if not 0 <= assessment["confidence"] <= 1:
        problems.append("CONFIDENCE_OUT_OF_RANGE")
    if any(p["party_type"] == "seller" and p["party_id"] not in sellers
           for p in output["root_cause_analysis"]["responsible_parties"]):
        problems.append("SELLER_NOT_IN_ENTITIES")
    return problems


def verify_output(output: dict[str, Any], consumed: set[str]) -> tuple[dict[str, Any], str]:
    """Check the invariants; on failure downgrade (never "repair" the conclusion)."""
    problems = _problems(output, consumed)
    if not problems:
        return output, "PASS"
    checked = copy.deepcopy(output)
    checked["evidence_refs"] = [r for r in checked["evidence_refs"] if r in consumed]
    checked["assessment"]["case_status"] = "needs_investigation"
    checked["assessment"]["confidence"] = min(checked["assessment"]["confidence"],
                                              CONF_INSUFFICIENT)
    checked["financial_resolution"]["recommended_refund_brl"] = 0
    checked["financial_resolution"]["refund_lines"] = []
    checked["resolution_actions"] = ["ESCALATE_TO_MANUAL_REVIEW"]
    return checked, f"DOWNGRADED_{problems[0]}"


# --- coordinator -----------------------------------------------------------------------

async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    case_id = case["case_id"]
    ctx = CaseContext(case_id, gateway, trace)
    hint: ClaimHint = parse_claim(case.get("customer_message", ""))
    order_ids = case.get("referenced_order_ids") or []
    order_id = order_ids[0] if order_ids else ""

    order, items = await order_agent(ctx, order_id) if order_id else (None, None)
    found = order is not None and order.get("found", True) is not False
    bundle = Bundle(order_id=order_id, received_at=case.get("received_at", ""), order=order,
                    items=items, payments=None, shipment=None, refunds=None)
    if found:  # specialists only investigate an order that exists
        bundle.payments = await payment_agent(ctx, order_id)
        bundle.shipment = await shipment_agent(ctx, order_id)
        bundle.refunds = await refund_agent(ctx, order_id)
    bundle.policies = await policy_agent(ctx, required_policy_topics(bundle, hint))

    decision = decide(bundle, hint)
    draft = build_output(case_id, decision, ctx)
    ctx.assign(VERIFIER, "VERIFY_OUTPUT")
    output, code = verify_output(draft, ctx.consumed)
    trace.emit(case_id=case_id, event_type="verification_completed", actor=VERIFIER,
               target=COORDINATOR, decision_code=code,
               evidence_refs=output["evidence_refs"][:20] or None,
               attributes={"primary_issue": output["assessment"]["primary_issue"],
                           "case_status": output["assessment"]["case_status"]})
    return output
