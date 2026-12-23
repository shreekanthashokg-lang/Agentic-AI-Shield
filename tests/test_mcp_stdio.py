"""Starts both MCP servers as real stdio subprocesses (the production transport)."""
import pytest

from core.mcp_gateway import McpGateway


@pytest.fixture
def stdio_gw(db_path):
    g = McpGateway("stdio")
    yield g
    g.close()


def test_initialization_and_tool_discovery(stdio_gw):
    assert set(stdio_gw.list_tools("db")) == {"check_fraud_status", "decide_refund", "execute_refund", "get_approval", "get_customer_history",
                                              "get_order_details", "get_transaction_history", "log_event", "prepare_refund",
                                              "reset_demo_data", "upsert_ticket", "verify_order_eligibility"}
    assert set(stdio_gw.list_tools("policy")) == {"get_policy", "list_policies", "reindex_policies", "search_policies"}


def test_tool_calls_and_error_responses(stdio_gw):
    assert stdio_gw.db("get_order_details", order_id="ORD-101")["order"]["amount"] == 1499
    assert stdio_gw.db("get_order_details", order_id="ORD-000")["error"] == "INVALID_ORDER_ID"
    assert stdio_gw.db("prepare_refund", ticket_id="T", order_id="ORD-102", amount=10, claim_type="damaged", rationale="x")["decision"] == "BLOCKED_FRAUD"
    r = stdio_gw.policy("search_policies", query="POL-409")
    assert r["ok"] and r["results"][0]["code"] == "POL-409" and r["embedder"] == "hashing"
    assert stdio_gw.policy("search_policies", query="x", top_k=99)["error"] == "INVALID_INPUT"
    assert stdio_gw.policy("search_policies", query="  ")["error"] == "INVALID_INPUT"
    assert stdio_gw.policy("get_policy", code="POL-999")["error"] == "POLICY_NOT_FOUND"
    assert len(stdio_gw.policy("list_policies")["policies"]) == 4
    assert stdio_gw.policy("reindex_policies")["error"] == "TOOL_NOT_ALLOWED"          # not in the agent whitelist
    assert stdio_gw.call("policy", "reindex_policies", {}, agent=False)["chunks"] >= 4   # admin path
