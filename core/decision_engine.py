"""Deterministic refund decision rules. The LLM never makes or overrides these decisions."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from config.settings import get_settings
from database.models import ClaimType, Decision
from utils.helpers import inr, parse_dt, utcnow

ELECTRONICS = {"electronics"}
_WORD_NUMS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
              "nine": 9, "ten": 10, "fourteen": 14, "thirty": 30}


@dataclass(frozen=True)
class Rules:
    damage_window_days: int
    high_value_threshold: float

    @classmethod
    def from_settings(cls) -> "Rules":
        s = get_settings()
        return cls(s.damage_window_days, s.high_value_threshold)


def parse_window_days(text: str) -> int | None:
    m = re.search(r"within\s+(\w+)\s+days?", text, re.IGNORECASE)
    if not m:
        return None
    token = m.group(1).lower()
    return int(token) if token.isdigit() else _WORD_NUMS.get(token)


def parse_threshold(text: str) -> float | None:
    m = re.search(r"exceed\w*\s+(?:₹|Rs\.?|INR)\s?([\d,]+)", text, re.IGNORECASE)
    return float(m.group(1).replace(",", "")) if m else None


def evaluate_refund(order: dict[str, Any] | None, customer: dict[str, Any] | None, claim_type: str,
                    requested_amount: float | None, rules: Rules | None = None,
                    now: datetime | None = None, has_open_approval: bool = False) -> dict[str, Any]:
    """Return {decision, reasons, required_policies, refund_amount, max_refundable, approval_level, checks}."""
    rules = rules or Rules.from_settings()
    now = now or utcnow()
    res: dict[str, Any] = {"decision": Decision.NEEDS_REVIEW.value, "reasons": [], "required_policies": [],
                           "refund_amount": 0.0, "max_refundable": 0.0, "approval_level": None, "checks": {}}

    def out(decision: Decision, reason: str, policies: list[str] | None = None) -> dict[str, Any]:
        res["decision"] = decision.value
        res["reasons"].append(reason)
        res["required_policies"] = policies or []
        return res

    if order is None:
        return out(Decision.ORDER_NOT_FOUND, "Order does not exist in the database.")
    if customer is None:
        return out(Decision.NEEDS_REVIEW, "Order has no matching customer record (data-quality issue).")

    res["checks"]["fraud_flag"] = bool(customer.get("fraud_flag"))
    if customer.get("fraud_flag"):
        return out(Decision.BLOCKED_FRAUD,
                   "Account is fraud-flagged; automated refunds are prohibited. Escalate to Security Operations.",
                   ["POL-409"])

    delivered = parse_dt(order.get("delivered_at"))
    problems = []
    if order.get("status") != "DELIVERED":
        problems.append(f"order status is {order.get('status')!r}, not DELIVERED")
    if delivered is None:
        problems.append("delivery timestamp is missing or unreadable")
    elif delivered > now:
        problems.append("delivery timestamp is in the future")
    res["checks"]["data_consistent"] = not problems
    if problems:
        return out(Decision.NEEDS_REVIEW, "Order data is inconsistent: " + "; ".join(problems) + ". Route to a human agent.")

    max_refundable = round(float(order["amount"]) - float(order.get("refunded_amount") or 0), 2)
    res["max_refundable"] = max(max_refundable, 0.0)
    if max_refundable <= 0:
        return out(Decision.ALREADY_REFUNDED,
                   f"Order {order['order_id']} has already been fully refunded ({inr(order['amount'])}).")
    if has_open_approval:
        return out(Decision.DUPLICATE_PENDING, "A refund approval for this order is already open.")

    days = (now - delivered).total_seconds() / 86400 if delivered else None
    res["checks"]["days_since_delivery"] = round(days, 2) if days is not None else None

    claim = ClaimType(claim_type) if claim_type in ClaimType._value2member_map_ else ClaimType.UNSPECIFIED
    if claim == ClaimType.UNSPECIFIED:
        return out(Decision.NEEDS_INFO, "Reason for the refund is not stated (damaged item vs. change of mind).")
    if claim == ClaimType.BUYER_REMORSE:
        if order["category"] in ELECTRONICS and order.get("item_condition") == "OPENED":
            return out(Decision.DENIED_POLICY,
                       "Opened electronics without a reported defect are not automatically eligible for a full "
                       "refund; a restocking fee may apply.", ["POL-512"])
        return out(Decision.NEEDS_REVIEW, "Change-of-mind refunds for this item have no automated policy; route to a human agent.")

    # claim == damaged
    if days is not None and days > rules.damage_window_days:
        return out(Decision.DENIED_POLICY,
                   f"Damage reported {days:.0f} days after delivery; window is {rules.damage_window_days} days.", ["POL-101"])

    amount = max_refundable if requested_amount is None else min(float(requested_amount), max_refundable)
    if requested_amount is not None and requested_amount > max_refundable:
        res["reasons"].append(f"Requested {inr(requested_amount)} exceeds refundable balance; capped at {inr(max_refundable)}.")
    policies = ["POL-101"]
    level = "AGENT"
    if amount > rules.high_value_threshold:
        level = "SUPERVISOR"
        policies.append("POL-204")
        res["reasons"].append(f"Refund of {inr(amount)} exceeds {inr(rules.high_value_threshold)}: supervisor approval mandatory.")
    res.update(refund_amount=round(amount, 2), approval_level=level)
    return out(Decision.ELIGIBLE,
               f"Damage claim within {rules.damage_window_days}-day window; subject to human verification and approval.", policies)
