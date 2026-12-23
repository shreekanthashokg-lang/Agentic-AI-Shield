"""Approval + refund execution state machine. All financial writes are simulated and server-enforced.

Lifecycle: prepare_refund -> PENDING; decide(APPROVE) -> APPROVED -> execute -> EXECUTED;
decide(REJECT) -> REJECTED.
Anything that fails revalidation at execution time becomes INVALIDATED and moves no money.
"""
from __future__ import annotations

import hashlib
import sqlite3
from typing import Any

from core.audit_logger import log_event
from core.decision_engine import Rules, evaluate_refund
from database.database import get_customer, get_order, transaction
from database.models import Decision
from utils.helpers import iso, new_id

ROLES = {"SUPPORT_AGENT": 1, "SUPERVISOR": 2}
LEVEL_REQUIRED = {"AGENT": 1, "SUPERVISOR": 2}


def compute_payload_hash(a: dict[str, Any]) -> str:
    raw = f"{a['approval_id']}|{a['ticket_id']}|{a['order_id']}|{a['customer_id']}|{float(a['amount']):.2f}|{a['claim_type']}"
    return hashlib.sha256(raw.encode()).hexdigest()


def _err(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": code, "message": message, **extra}


def _approval(conn: sqlite3.Connection, approval_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM pending_approvals WHERE approval_id=?", (approval_id,)).fetchone()
    return dict(row) if row else None


def get_approval(conn: sqlite3.Connection, approval_id: str) -> dict[str, Any] | None:
    return _approval(conn, approval_id)


def prepare_refund(conn: sqlite3.Connection, *, ticket_id: str, order_id: str, amount: float,
                   claim_type: str, rationale: str, rules: Rules | None = None) -> dict[str, Any]:
    """Re-run eligibility server-side and create a PENDING approval bound to the exact transaction."""
    with transaction(conn):
        order = get_order(conn, order_id)
        customer = get_customer(conn, order["customer_id"]) if order else None
        open_row = conn.execute("SELECT approval_id FROM pending_approvals WHERE order_id=? AND status IN ('PENDING','APPROVED')",
                                (order_id,)).fetchone()
        ev = evaluate_refund(order, customer, claim_type, amount, rules, has_open_approval=bool(open_row))
        if ev["decision"] != Decision.ELIGIBLE.value:
            log_event(conn, ticket_id, "db_server", "PREPARE_REFUND_REFUSED", {"order_id": order_id, "decision": ev["decision"]})
            return _err("NOT_ELIGIBLE", "; ".join(ev["reasons"]), decision=ev["decision"])
        if round(float(amount), 2) > ev["refund_amount"] + 1e-9:
            return _err("AMOUNT_EXCEEDS_ELIGIBLE", f"Amount {amount} exceeds eligible {ev['refund_amount']}")
        record = {"approval_id": new_id("APR"), "ticket_id": ticket_id, "order_id": order_id,
                  "customer_id": order["customer_id"], "amount": round(float(amount), 2), "claim_type": claim_type}
        record.update(rationale=rationale[:1000], required_level=ev["approval_level"], status="PENDING",
                      payload_hash=compute_payload_hash(record), created_at=iso())
        conn.execute(
            "INSERT INTO pending_approvals(approval_id,ticket_id,order_id,customer_id,amount,claim_type,rationale,"
            "required_level,status,payload_hash,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (record["approval_id"], ticket_id, order_id, record["customer_id"], record["amount"], claim_type,
             record["rationale"], record["required_level"], "PENDING", record["payload_hash"], record["created_at"]))
        log_event(conn, ticket_id, "db_server", "APPROVAL_REQUESTED",
                  {"approval_id": record["approval_id"], "order_id": order_id, "amount": record["amount"], "level": record["required_level"]})
    return {"ok": True, "approval": record}


def decide_refund(conn: sqlite3.Connection, *, approval_id: str, decision: str, approver: str,
                  approver_role: str, reason: str, payload_hash: str) -> dict[str, Any]:
    decision = (decision or "").upper()
    approver = (approver or "").strip()
    if decision not in {"APPROVE", "REJECT"}:
        return _err("BAD_DECISION", "decision must be APPROVE or REJECT")
    if not approver or approver_role not in ROLES:
        return _err("BAD_APPROVER", "approver name and a valid role (SUPPORT_AGENT|SUPERVISOR) are required")
    with transaction(conn):
        a = _approval(conn, approval_id)
        if a is None:
            return _err("NOT_FOUND", "approval not found")
        if a["status"] != "PENDING":
            log_event(conn, a["ticket_id"], approver, "DECISION_REFUSED_STALE", {"approval_id": approval_id, "status": a["status"]})
            return _err("NOT_PENDING", f"approval is {a['status']}, not PENDING")
        if payload_hash != a["payload_hash"] or compute_payload_hash(a) != a["payload_hash"]:
            log_event(conn, a["ticket_id"], approver, "DECISION_REFUSED_HASH_MISMATCH", {"approval_id": approval_id})
            return _err("PAYLOAD_MISMATCH", "approval payload does not match the proposed transaction")
        if decision == "APPROVE" and ROLES[approver_role] < LEVEL_REQUIRED[a["required_level"]]:
            log_event(conn, a["ticket_id"], approver, "DECISION_REFUSED_AUTHORITY",
                      {"approval_id": approval_id, "role": approver_role, "required": a["required_level"]})
            return _err("INSUFFICIENT_AUTHORITY", f"{a['required_level']} approval required (POL-204); role was {approver_role}")
        new_status = "APPROVED" if decision == "APPROVE" else "REJECTED"
        conn.execute("UPDATE pending_approvals SET status=?, decided_by=?, decided_role=?, decided_at=?, decision_reason=? "
                     "WHERE approval_id=? AND status='PENDING'", (new_status, approver, approver_role, iso(), (reason or "")[:500], approval_id))
        log_event(conn, a["ticket_id"], approver, f"REFUND_{new_status}", {"approval_id": approval_id, "role": approver_role, "reason": reason})
    return {"ok": True, "status": new_status, "approval_id": approval_id}


def _invalidate(conn: sqlite3.Connection, a: dict[str, Any], why: str) -> dict[str, Any]:
    conn.execute("UPDATE pending_approvals SET status='INVALIDATED', decision_reason=? WHERE approval_id=?", (why[:500], a["approval_id"]))
    log_event(conn, a["ticket_id"], "db_server", "EXECUTION_INVALIDATED", {"approval_id": a["approval_id"], "why": why})
    return _err("REVALIDATION_FAILED", why, invalidated=True)


def execute_refund(conn: sqlite3.Connection, *, approval_id: str, payload_hash: str,
                   rules: Rules | None = None) -> dict[str, Any]:
    """Execute a simulated refund exactly once, only for an APPROVED, untampered, still-valid approval."""
    conn.execute("BEGIN IMMEDIATE")
    committed = False
    try:
        a = _approval(conn, approval_id)
        if a is None:
            return _err("NOT_FOUND", "approval not found")
        if a["status"] == "EXECUTED":
            return _err("ALREADY_EXECUTED", "refund already executed; duplicate execution blocked")
        if a["status"] != "APPROVED":
            return _err("NOT_APPROVED", f"approval status is {a['status']}; execution requires APPROVED")
        if payload_hash != a["payload_hash"] or compute_payload_hash(a) != a["payload_hash"]:
            return _err("PAYLOAD_MISMATCH", "approved payload does not match the stored transaction (tampering or stale request)")
        if conn.execute("SELECT 1 FROM transactions WHERE approval_id=?", (approval_id,)).fetchone():
            return _err("ALREADY_EXECUTED", "a transaction already exists for this approval")

        order = get_order(conn, a["order_id"])
        customer = get_customer(conn, a["customer_id"])
        # Revalidate against *current* data, excluding this approval from the open-approval check.
        ev = evaluate_refund(order, customer, a["claim_type"], a["amount"], rules, has_open_approval=False)
        if ev["decision"] != Decision.ELIGIBLE.value:
            result = _invalidate(conn, a, f"{ev['decision']}: {'; '.join(ev['reasons'])}")
            conn.execute("COMMIT"); committed = True
            return result
        if a["amount"] > ev["refund_amount"] + 1e-9:
            result = _invalidate(conn, a, "approved amount exceeds the currently refundable balance")
            conn.execute("COMMIT"); committed = True
            return result

        txn_id = new_id("TXN")
        new_refunded = round(float(order["refunded_amount"]) + a["amount"], 2)
        status = "FULL" if new_refunded + 1e-9 >= float(order["amount"]) else "PARTIAL"
        conn.execute("INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?)",
                     (txn_id, approval_id, a["order_id"], a["customer_id"], a["amount"], "REFUND_SIMULATED",
                      "COMPLETED", a["decided_by"], iso()))
        conn.execute("UPDATE orders SET refunded_amount=?, refund_status=? WHERE order_id=?", (new_refunded, status, a["order_id"]))
        conn.execute("UPDATE pending_approvals SET status='EXECUTED' WHERE approval_id=? AND status='APPROVED'", (approval_id,))
        log_event(conn, a["ticket_id"], "db_server", "REFUND_EXECUTED_SIMULATED",
                  {"txn_id": txn_id, "approval_id": approval_id, "order_id": a["order_id"], "amount": a["amount"], "approved_by": a["decided_by"]})
        conn.execute("COMMIT"); committed = True
        return {"ok": True, "txn_id": txn_id, "order_id": a["order_id"], "amount": a["amount"],
                "refund_status": status, "approved_by": a["decided_by"], "simulated": True}
    except sqlite3.IntegrityError as exc:
        return _err("INTEGRITY_BLOCKED", f"database integrity rule blocked the write: {exc}")
    finally:
        if not committed:
            conn.execute("ROLLBACK")
