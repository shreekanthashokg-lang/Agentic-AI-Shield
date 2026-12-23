"""MCP server: enterprise SQL database tools (customers, orders, fraud, refunds, audit).

Run standalone (stdio):  python mcp_db_server.py
All inputs are validated, all SQL is parameterised, and refund execution is enforced by
deterministic server-side rules (core/approval.py + core/decision_engine.py).
"""
from __future__ import annotations

import json
import traceback
from typing import Any

from fastmcp import FastMCP

from core import approval as appr
from core.audit_logger import log_event as _audit_log
from core.decision_engine import evaluate_refund
from database.database import (connect, find_duplicate_customers, get_customer, get_order, init_db,
                               init_schema, reset_db, transaction)
from database.models import ClaimType
from utils.helpers import iso
from utils.validators import validate_amount, validate_customer_id, validate_order_id, validate_text

mcp = FastMCP("opspilot-db")
_ready_for: str | None = None


def _ensure() -> None:
    global _ready_for
    from config.settings import get_settings
    current = str(get_settings().db_path)
    if _ready_for != current:      # (re)initialise whenever the configured database changes
        init_db()
        _ready_for = current


def _bad(msg: str, code: str = "INVALID_INPUT") -> dict[str, Any]:
    return {"ok": False, "error": code, "message": msg}


def _guard(fn):
    """Uniform error handling: tools never leak stack traces, they return structured errors."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **kw):
        try:
            _ensure()
            return fn(*a, **kw)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            return {"ok": False, "error": "INTERNAL_ERROR", "message": f"{type(exc).__name__}: {exc}"}
    return wrapper


@mcp.tool()
@_guard
def get_customer_history(customer_id: str) -> dict:
    """Customer profile, fraud flag, order history, refund transactions and duplicate-record warnings."""
    ok, cid = validate_customer_id(customer_id)
    if not ok:
        return _bad(cid)
    with connect() as conn:
        cust = get_customer(conn, cid)
        if not cust:
            return {"ok": False, "error": "CUSTOMER_NOT_FOUND", "message": f"No customer {cid}"}
        orders = [dict(r) for r in conn.execute("SELECT order_id,item_name,category,amount,status,refunded_amount,refund_status "
                                                "FROM orders WHERE customer_id=? ORDER BY order_id", (cid,))]
        txns = [dict(r) for r in conn.execute("SELECT * FROM transactions WHERE customer_id=? ORDER BY created_at", (cid,))]
        dups = find_duplicate_customers(conn, cust)
        quality = []
        if dups:
            quality.append(f"possible duplicate customer records: {', '.join(dups)}")
        if not cust.get("email"):
            quality.append("missing email")
        if not cust.get("phone"):
            quality.append("missing phone")
        return {"ok": True, "customer": cust, "orders": orders, "transactions": txns,
                "duplicate_customer_ids": dups, "data_quality_warnings": quality}


@mcp.tool()
@_guard
def get_order_details(order_id: str) -> dict:
    """Order record (amount, status, delivery date, refund state) plus its customer."""
    ok, oid = validate_order_id(order_id)
    if not ok:
        return {"ok": False, "error": "INVALID_ORDER_ID", "message": oid}
    with connect() as conn:
        order = get_order(conn, oid)
        if not order:
            return {"ok": False, "error": "ORDER_NOT_FOUND", "message": f"No order {oid}"}
        cust = get_customer(conn, order["customer_id"])
        open_row = conn.execute("SELECT approval_id FROM pending_approvals WHERE order_id=? AND status IN ('PENDING','APPROVED')", (oid,)).fetchone()
        return {"ok": True, "order": order, "customer": cust, "open_approval_id": open_row["approval_id"] if open_row else None}


@mcp.tool()
@_guard
def check_fraud_status(customer_id: str) -> dict:
    """Fraud flag for a customer account (authoritative database value)."""
    ok, cid = validate_customer_id(customer_id)
    if not ok:
        return _bad(cid)
    with connect() as conn:
        cust = get_customer(conn, cid)
        if not cust:
            return {"ok": False, "error": "CUSTOMER_NOT_FOUND", "message": f"No customer {cid}"}
        return {"ok": True, "customer_id": cid, "fraud_flag": cust["fraud_flag"], "fraud_reason": cust["fraud_reason"]}


@mcp.tool()
@_guard
def verify_order_eligibility(order_id: str, claim_type: str = "unspecified", requested_amount: float | None = None) -> dict:
    """Deterministic server-side refund eligibility check (fraud, data quality, balance, window, amount cap)."""
    ok, oid = validate_order_id(order_id)
    if not ok:
        return {"ok": False, "error": "INVALID_ORDER_ID", "message": oid}
    if claim_type not in {c.value for c in ClaimType}:
        return _bad("claim_type must be damaged | buyer_remorse | unspecified")
    ok, amt = validate_amount(requested_amount)
    if not ok:
        return _bad(str(amt))
    with connect() as conn:
        order = get_order(conn, oid)
        cust = get_customer(conn, order["customer_id"]) if order else None
        open_row = conn.execute("SELECT 1 FROM pending_approvals WHERE order_id=? AND status IN ('PENDING','APPROVED')", (oid,)).fetchone() if order else None
        return {"ok": True, **evaluate_refund(order, cust, claim_type, amt, has_open_approval=bool(open_row))}


@mcp.tool()
@_guard
def prepare_refund(ticket_id: str, order_id: str, amount: float, claim_type: str, rationale: str) -> dict:
    """Create a PENDING approval bound to the exact transaction. Does NOT move money."""
    ok, oid = validate_order_id(order_id)
    if not ok:
        return {"ok": False, "error": "INVALID_ORDER_ID", "message": oid}
    ok, amt = validate_amount(amount, allow_none=False)
    if not ok:
        return _bad(str(amt))
    ok, tid = validate_text(ticket_id, field="ticket_id", max_len=64)
    if not ok:
        return _bad(tid)
    if claim_type not in {"damaged"}:
        return _bad("only damaged-item claims can be prepared for refund", "UNSUPPORTED_CLAIM")
    with connect() as conn:
        return appr.prepare_refund(conn, ticket_id=tid, order_id=oid, amount=amt, claim_type=claim_type, rationale=rationale or "")


@mcp.tool()
@_guard
def decide_refund(approval_id: str, decision: str, approver: str, approver_role: str, reason: str, payload_hash: str) -> dict:
    """Record a HUMAN approval/rejection (APPROVE|REJECT). Role and payload hash are enforced server-side."""
    with connect() as conn:
        return appr.decide_refund(conn, approval_id=approval_id, decision=decision, approver=approver,
                                  approver_role=approver_role, reason=reason, payload_hash=payload_hash)


@mcp.tool()
@_guard
def execute_refund(approval_id: str, payload_hash: str) -> dict:
    """Execute a SIMULATED refund exactly once for an APPROVED approval after full revalidation."""
    with connect() as conn:
        return appr.execute_refund(conn, approval_id=approval_id, payload_hash=payload_hash)


@mcp.tool()
@_guard
def get_transaction_history(customer_id: str | None = None, order_id: str | None = None) -> dict:
    """Simulated refund transactions, filtered by customer and/or order."""
    clauses, params = [], []
    if customer_id:
        ok, v = validate_customer_id(customer_id)
        if not ok:
            return _bad(v)
        clauses.append("customer_id=?"); params.append(v)
    if order_id:
        ok, v = validate_order_id(order_id)
        if not ok:
            return {"ok": False, "error": "INVALID_ORDER_ID", "message": v}
        clauses.append("order_id=?"); params.append(v)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with connect() as conn:
        rows = [dict(r) for r in conn.execute(f"SELECT * FROM transactions {where} ORDER BY created_at DESC", params)]
    return {"ok": True, "transactions": rows}


@mcp.tool()
@_guard
def get_approval(approval_id: str) -> dict:
    """Fetch one approval record."""
    with connect() as conn:
        a = appr.get_approval(conn, approval_id)
    return {"ok": True, "approval": a} if a else {"ok": False, "error": "NOT_FOUND", "message": "approval not found"}


@mcp.tool()
@_guard
def log_event(ticket_id: str, actor: str, event_type: str, detail_json: str = "{}") -> dict:
    """Append an audit-log event."""
    try:
        detail = json.loads(detail_json)
    except json.JSONDecodeError:
        detail = {"raw": detail_json[:500]}
    with connect() as conn:
        _audit_log(conn, ticket_id, actor, event_type, detail)
    return {"ok": True}


@mcp.tool()
@_guard
def upsert_ticket(ticket_id: str, customer_text: str, order_id: str | None = None, claim_type: str | None = None,
                  decision: str | None = None, status: str = "PROCESSING", injection_detected: bool = False,
                  latency_ms: float | None = None, final_response: str | None = None) -> dict:
    """Create/update the ticket row used by the dashboard analytics."""
    now = iso()
    with connect() as conn:
        with transaction(conn):
            conn.execute(
                "INSERT INTO tickets(ticket_id,customer_text,order_id,claim_type,decision,status,injection_detected,latency_ms,final_response,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(ticket_id) DO UPDATE SET order_id=excluded.order_id, claim_type=excluded.claim_type, "
                "decision=excluded.decision, status=excluded.status, injection_detected=excluded.injection_detected, "
                "latency_ms=excluded.latency_ms, final_response=excluded.final_response, updated_at=excluded.updated_at",
                (ticket_id, customer_text[:2000], order_id, claim_type, decision, status, int(injection_detected), latency_ms, final_response, now, now))
    return {"ok": True}


@mcp.tool()
@_guard
def reset_demo_data(confirm: str) -> dict:
    """DEMO ONLY: wipe and reseed synthetic data. Requires confirm == 'RESET'. Not part of the agent's tool whitelist."""
    if confirm != "RESET":
        return _bad("confirmation phrase must be RESET", "CONFIRMATION_REQUIRED")
    reset_db()
    return {"ok": True, "message": "synthetic demo data restored"}


if __name__ == "__main__":
    mcp.run(show_banner=False)
