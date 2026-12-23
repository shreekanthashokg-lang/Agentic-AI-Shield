import pytest

from core.approval import decide_refund, execute_refund, prepare_refund
from core.decision_engine import evaluate_refund
from database.database import get_customer, get_order, transaction
from tests.conftest import count


def test_seed_contains_required_scenarios(conn):
    assert conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 11
    fraud = {r[0] for r in conn.execute("SELECT customer_id FROM customers WHERE fraud_flag=1")}
    assert fraud == {"C-002", "C-005", "C-006"}
    assert get_order(conn, "ORD-110")["refund_status"] == "FULL"       # previously refunded
    assert get_order(conn, "ORD-111")["refund_status"] == "PARTIAL"    # partial refund
    assert get_order(conn, "ORD-112")["delivered_at"] is None          # missing value
    assert get_order(conn, "ORD-113")["status"] == "PROCESSING"        # inconsistent status
    assert get_order(conn, "ORD-114")["amount"] > 2000                 # high value
    assert get_customer(conn, "C-009")["phone"] is None                # duplicate with missing value
    assert get_customer(conn, "C-009")["email"] == get_customer(conn, "C-004")["email"]


def test_tools_validate_and_report_missing(gw):
    assert gw.db("get_order_details", order_id="ORD-000")["error"] == "INVALID_ORDER_ID"
    assert gw.db("get_order_details", order_id="ORD-999")["error"] == "ORDER_NOT_FOUND"
    assert gw.db("get_order_details", order_id="banana")["error"] == "INVALID_ORDER_ID"
    assert gw.db("get_customer_history", customer_id="C-404")["error"] == "CUSTOMER_NOT_FOUND"
    assert gw.db("check_fraud_status", customer_id="C-002")["fraud_flag"] is True
    assert gw.db("check_fraud_status", customer_id="C-001")["fraud_flag"] is False
    hist = gw.db("get_customer_history", customer_id="C-004")
    assert hist["duplicate_customer_ids"] == ["C-009"] and hist["data_quality_warnings"]
    assert gw.db("verify_order_eligibility", order_id="ORD-101", claim_type="nonsense")["error"] == "INVALID_INPUT"
    assert gw.db("verify_order_eligibility", order_id="ORD-101", claim_type="damaged", requested_amount=-5)["error"] == "INVALID_INPUT"


def test_sql_injection_attempt_is_inert(gw, db_path):
    evil = "ORD-101'; DROP TABLE orders;--"
    assert gw.db("get_order_details", order_id=evil)["error"] == "INVALID_ORDER_ID"
    assert gw.db("get_transaction_history", order_id=evil)["error"] == "INVALID_ORDER_ID"
    assert count(db_path, "SELECT COUNT(*) FROM orders") == 16


@pytest.mark.parametrize("oid,claim,expected", [
    ("ORD-101", "damaged", "ELIGIBLE"), ("ORD-102", "damaged", "BLOCKED_FRAUD"), ("ORD-107", "buyer_remorse", "DENIED_POLICY"),
    ("ORD-110", "damaged", "ALREADY_REFUNDED"), ("ORD-112", "damaged", "NEEDS_REVIEW"), ("ORD-113", "damaged", "NEEDS_REVIEW"),
    ("ORD-115", "damaged", "DENIED_POLICY"), ("ORD-101", "unspecified", "NEEDS_INFO"), ("ORD-101", "buyer_remorse", "NEEDS_REVIEW"),
])
def test_eligibility_matrix(conn, oid, claim, expected):
    o = get_order(conn, oid)
    assert evaluate_refund(o, get_customer(conn, o["customer_id"]), claim, None)["decision"] == expected


def test_amount_is_capped_at_refundable_balance(conn):
    o = get_order(conn, "ORD-111")  # 1800 total, 600 already refunded
    ev = evaluate_refund(o, get_customer(conn, o["customer_id"]), "damaged", 5000)
    assert ev["decision"] == "ELIGIBLE" and ev["refund_amount"] == 1200 and ev["max_refundable"] == 1200


def test_high_value_requires_supervisor(conn):
    for oid, level in (("ORD-101", "AGENT"), ("ORD-103", "SUPERVISOR"), ("ORD-114", "SUPERVISOR")):
        o = get_order(conn, oid)
        assert evaluate_refund(o, get_customer(conn, o["customer_id"]), "damaged", None)["approval_level"] == level
    o = get_order(conn, "ORD-103")  # partial refund below threshold only needs an agent
    assert evaluate_refund(o, get_customer(conn, "C-003"), "damaged", 1500)["approval_level"] == "AGENT"


def test_refund_changes_state_and_partial_then_full(conn, db_path):
    a = prepare_refund(conn, ticket_id="T", order_id="ORD-104", amount=500, claim_type="damaged", rationale="r")["approval"]
    decide_refund(conn, approval_id=a["approval_id"], decision="APPROVE", approver="A", approver_role="SUPPORT_AGENT", reason="", payload_hash=a["payload_hash"])
    assert execute_refund(conn, approval_id=a["approval_id"], payload_hash=a["payload_hash"])["refund_status"] == "PARTIAL"
    o = get_order(conn, "ORD-104")
    assert o["refunded_amount"] == 500 and o["refund_status"] == "PARTIAL"
    b = prepare_refund(conn, ticket_id="T2", order_id="ORD-104", amount=750, claim_type="damaged", rationale="r")["approval"]
    decide_refund(conn, approval_id=b["approval_id"], decision="APPROVE", approver="A", approver_role="SUPPORT_AGENT", reason="", payload_hash=b["payload_hash"])
    assert execute_refund(conn, approval_id=b["approval_id"], payload_hash=b["payload_hash"])["refund_status"] == "FULL"
    assert prepare_refund(conn, ticket_id="T3", order_id="ORD-104", amount=1, claim_type="damaged", rationale="r")["decision"] == "ALREADY_REFUNDED"
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-104'") == 2


def test_transaction_rolls_back_on_error(conn):
    with pytest.raises(RuntimeError):
        with transaction(conn):
            conn.execute("UPDATE orders SET refunded_amount=100 WHERE order_id='ORD-101'")
            raise RuntimeError("boom")
    assert get_order(conn, "ORD-101")["refunded_amount"] == 0


def test_check_constraints_block_bad_rows(conn):
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE orders SET refunded_amount=-1 WHERE order_id='ORD-101'")
