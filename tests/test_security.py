import threading

from core.approval import decide_refund, execute_refund, prepare_refund
from tests.conftest import count


def _pending(conn, oid="ORD-101", amount=1499, ticket="T1"):
    r = prepare_refund(conn, ticket_id=ticket, order_id=oid, amount=amount, claim_type="damaged", rationale="r")
    assert r["ok"], r
    return r["approval"]


def _approve(conn, a, role="SUPERVISOR"):
    return decide_refund(conn, approval_id=a["approval_id"], decision="APPROVE", approver="Sam", approver_role=role, reason="ok", payload_hash=a["payload_hash"])


def test_cannot_execute_without_approval(conn, db_path):
    a = _pending(conn)
    assert execute_refund(conn, approval_id=a["approval_id"], payload_hash=a["payload_hash"])["error"] == "NOT_APPROVED"
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-101'") == 0


def test_rejected_refund_never_executes(conn, db_path):
    a = _pending(conn)
    decide_refund(conn, approval_id=a["approval_id"], decision="REJECT", approver="Sam", approver_role="SUPERVISOR", reason="no", payload_hash=a["payload_hash"])
    assert execute_refund(conn, approval_id=a["approval_id"], payload_hash=a["payload_hash"])["error"] == "NOT_APPROVED"
    assert count(db_path, "SELECT refunded_amount FROM orders WHERE order_id='ORD-101'") == 0
    assert _approve(conn, a)["error"] == "NOT_PENDING"      # a rejected request cannot be flipped to approved


def test_forged_or_stale_payload_hash_rejected(conn):
    a = _pending(conn)
    assert decide_refund(conn, approval_id=a["approval_id"], decision="APPROVE", approver="X", approver_role="SUPERVISOR", reason="", payload_hash="0" * 64)["error"] == "PAYLOAD_MISMATCH"
    assert _approve(conn, a)["ok"]
    assert execute_refund(conn, approval_id=a["approval_id"], payload_hash="f" * 64)["error"] == "PAYLOAD_MISMATCH"


def test_tampered_amount_in_database_blocks_execution(conn, db_path):
    a = _pending(conn)
    _approve(conn, a)
    conn.execute("UPDATE pending_approvals SET amount=1.0 WHERE approval_id=?", (a["approval_id"],))   # attacker edits the row
    assert execute_refund(conn, approval_id=a["approval_id"], payload_hash=a["payload_hash"])["error"] == "PAYLOAD_MISMATCH"
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-101'") == 0


def test_revalidation_blocks_account_flagged_after_approval(conn, db_path):
    a = _pending(conn)
    _approve(conn, a)
    conn.execute("UPDATE customers SET fraud_flag=1 WHERE customer_id='C-001'")
    r = execute_refund(conn, approval_id=a["approval_id"], payload_hash=a["payload_hash"])
    assert r["error"] == "REVALIDATION_FAILED" and r["invalidated"]
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-101'") == 0
    assert count(db_path, "SELECT status FROM pending_approvals WHERE approval_id=?", (a["approval_id"],)) == "INVALIDATED"


def test_revalidation_blocks_refund_made_in_between(conn, db_path):
    a = _pending(conn)
    _approve(conn, a)
    conn.execute("UPDATE orders SET refunded_amount=1499, refund_status='FULL' WHERE order_id='ORD-101'")
    assert execute_refund(conn, approval_id=a["approval_id"], payload_hash=a["payload_hash"])["error"] == "REVALIDATION_FAILED"
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-101'") == 0


def test_duplicate_refund_attempts_blocked(conn, db_path):
    a = _pending(conn)
    assert prepare_refund(conn, ticket_id="T2", order_id="ORD-101", amount=1499, claim_type="damaged", rationale="r")["decision"] == "DUPLICATE_PENDING"
    _approve(conn, a)
    assert execute_refund(conn, approval_id=a["approval_id"], payload_hash=a["payload_hash"])["ok"]
    assert execute_refund(conn, approval_id=a["approval_id"], payload_hash=a["payload_hash"])["error"] == "ALREADY_EXECUTED"
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-101'") == 1


def test_concurrent_execution_yields_exactly_one_transaction(db_path):
    from database.database import connect
    with connect(db_path) as c:
        a = _pending(c)
        _approve(c, a)
    results = []

    def go():
        with connect(db_path) as c:
            results.append(execute_refund(c, approval_id=a["approval_id"], payload_hash=a["payload_hash"]))
    threads = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert sum(r.get("ok", False) for r in results) == 1
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-101'") == 1


def test_high_value_requires_supervisor_role(conn):
    a = _pending(conn, "ORD-103", 2999)
    assert a["required_level"] == "SUPERVISOR"
    assert _approve(conn, a, role="SUPPORT_AGENT")["error"] == "INSUFFICIENT_AUTHORITY"
    assert _approve(conn, a, role="SUPERVISOR")["ok"]


def test_cannot_prepare_for_fraud_missing_or_excess(conn):
    assert prepare_refund(conn, ticket_id="T", order_id="ORD-102", amount=100, claim_type="damaged", rationale="r")["decision"] == "BLOCKED_FRAUD"
    assert prepare_refund(conn, ticket_id="T", order_id="ORD-999", amount=100, claim_type="damaged", rationale="r")["decision"] == "ORDER_NOT_FOUND"
    assert prepare_refund(conn, ticket_id="T", order_id="ORD-101", amount=99999, claim_type="damaged", rationale="r")["error"] == "AMOUNT_EXCEEDS_ELIGIBLE"


def test_bad_approver_and_decision_values(conn):
    a = _pending(conn)
    assert decide_refund(conn, approval_id=a["approval_id"], decision="MAYBE", approver="x", approver_role="SUPERVISOR", reason="", payload_hash=a["payload_hash"])["error"] == "BAD_DECISION"
    assert decide_refund(conn, approval_id=a["approval_id"], decision="APPROVE", approver="", approver_role="SUPERVISOR", reason="", payload_hash=a["payload_hash"])["error"] == "BAD_APPROVER"
    assert decide_refund(conn, approval_id=a["approval_id"], decision="APPROVE", approver="x", approver_role="CUSTOMER", reason="", payload_hash=a["payload_hash"])["error"] == "BAD_APPROVER"


def test_agent_tool_whitelist_and_reset_confirmation(gw, db_path):
    assert gw.call("db", "reset_demo_data", {"confirm": "RESET"})["error"] == "TOOL_NOT_ALLOWED"      # agent path
    assert gw.call("db", "reset_demo_data", {"confirm": "nope"}, agent=False)["error"] == "CONFIRMATION_REQUIRED"
    assert gw.call("db", "reset_demo_data", {"confirm": "RESET"}, agent=False)["ok"]
