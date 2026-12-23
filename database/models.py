from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel


class Decision(StrEnum):
    ELIGIBLE = "ELIGIBLE"                  # eligible, still requires human approval
    PENDING_APPROVAL = "PENDING_APPROVAL"  # approval request created, graph paused
    BLOCKED_FRAUD = "BLOCKED_FRAUD"
    DENIED_POLICY = "DENIED_POLICY"
    ALREADY_REFUNDED = "ALREADY_REFUNDED"
    DUPLICATE_PENDING = "DUPLICATE_PENDING"
    ORDER_NOT_FOUND = "ORDER_NOT_FOUND"
    INVALID_ORDER_ID = "INVALID_ORDER_ID"
    NEEDS_INFO = "NEEDS_INFO"
    NEEDS_REVIEW = "NEEDS_REVIEW"          # data-quality / ungrounded -> human agent
    REFUND_EXECUTED = "REFUND_EXECUTED"
    REFUND_REJECTED = "REFUND_REJECTED"
    EXECUTION_FAILED = "EXECUTION_FAILED"


class ClaimType(StrEnum):
    DAMAGED = "damaged"
    BUYER_REMORSE = "buyer_remorse"
    UNSPECIFIED = "unspecified"


class Customer(BaseModel):
    customer_id: str
    name: str
    email: str | None = None
    phone: str | None = None
    fraud_flag: bool = False
    fraud_reason: str | None = None


class Order(BaseModel):
    order_id: str
    customer_id: str
    item_name: str
    category: str
    amount: float
    status: str
    delivered_at: str | None = None
    item_condition: str = "UNKNOWN"
    refunded_amount: float = 0.0
    refund_status: str = "NONE"
