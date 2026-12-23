from __future__ import annotations

from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    ticket_id: str
    raw_text: str
    clean_text: str
    injection_flags: list[str]
    claim_type: str
    extraction_source: str
    mentioned_orders: list[str]
    order_id: str | None
    requested_amount: float | None
    order: dict[str, Any] | None
    customer: dict[str, Any] | None
    customer_summary: dict[str, Any]
    fraud: dict[str, Any]
    open_approval_id: str | None
    policies: list[dict[str, Any]]
    eligibility: dict[str, Any]
    citations: list[dict[str, Any]]
    decision: str | None
    decision_reasons: list[str]
    approval: dict[str, Any] | None
    human: dict[str, Any] | None
    human_error: str | None
    execution: dict[str, Any] | None
    internal_summary: str
    final_response: str
    proc_ms: float
