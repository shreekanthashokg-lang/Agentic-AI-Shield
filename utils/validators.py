"""Deterministic input validation. Customer text is untrusted; only validated values are used."""
from __future__ import annotations

import re

ORDER_ID_RE = re.compile(r"^ORD-\d{3,6}$")
ORDER_MENTION_RE = re.compile(r"\bORD[-\s_]?(\d{1,6})\b", re.IGNORECASE)
CUSTOMER_ID_RE = re.compile(r"^C-\d{3,6}$")
APPROVAL_ID_RE = re.compile(r"^APR-[A-Z0-9]{3,16}(-[A-Z0-9]{1,8})?$")


def validate_order_id(value: object) -> tuple[bool, str]:
    """Returns (ok, normalised_id_or_error). ORD-000 style all-zero ids are reserved/invalid."""
    if not isinstance(value, str):
        return False, "order_id must be a string"
    v = value.strip().upper()
    if not ORDER_ID_RE.match(v):
        return False, "order_id must look like ORD-123"
    if int(v.split("-")[1]) == 0:
        return False, "order_id ORD-000 is reserved/invalid"
    return True, v


def validate_customer_id(value: object) -> tuple[bool, str]:
    if isinstance(value, str) and CUSTOMER_ID_RE.match(value.strip().upper()):
        return True, value.strip().upper()
    return False, "customer_id must look like C-001"


def validate_amount(value: object, *, allow_none: bool = True) -> tuple[bool, float | None | str]:
    if value is None:
        return (True, None) if allow_none else (False, "amount is required")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False, "amount must be a number"
    if value != value or value in (float("inf"), float("-inf")):
        return False, "amount must be finite"
    if value <= 0:
        return False, "amount must be greater than zero"
    return True, round(float(value), 2)


def validate_text(value: object, *, field: str, max_len: int = 2000, required: bool = True) -> tuple[bool, str]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return (False, f"{field} is required") if required else (True, "")
    if not isinstance(value, str):
        return False, f"{field} must be a string"
    cleaned = "".join(ch for ch in value if ch == "\n" or ch == "\t" or ord(ch) >= 32)
    return True, cleaned[:max_len].strip()
