"""Headless UI tests using Streamlit's AppTest (renders app.py and clicks real widgets)."""
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from tests.conftest import count

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture
def at(db_path, tmp_path, monkeypatch):
    monkeypatch.setenv("OPSPILOT_CHECKPOINT_PATH", str(tmp_path / "cp.db"))
    st.cache_resource.clear()
    app = AppTest.from_file(APP, default_timeout=60).run()
    assert not app.exception
    return app


def run_sample(at, label):
    at.selectbox(key="sample_choice").select(label).run()
    at.button(key="run_agent").click().run()
    assert not at.exception
    return at


def test_dashboard_renders_with_real_database_values(at):
    assert [t.label for t in at.tabs][:6] == ["📊 Overview", "🎫 Support Desk", "✅ Approvals", "📚 Policy Search", "🗄️ Database", "Customers"]
    assert len(at.dataframe) >= 6          # database panel shows live tables
    assert any("No tickets yet" in i.value for i in at.info)


def test_ticket_run_shows_response_activity_policy_and_approval_controls(at, db_path):
    run_sample(at, "TC-01 · Eligible refunds · ORD-101")
    html = " ".join(m.value for m in at.markdown)
    assert "POL-101" in html and "Ticket received" in html and "Fraud validation completed" in html and "Awaiting human approval" in html
    assert {"approve_desk", "reject_desk"} <= {b.key for b in at.button}
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-101'") == 0


def test_approve_button_executes_exactly_once(at, db_path):
    run_sample(at, "TC-01 · Eligible refunds · ORD-101")
    at.button(key="approve_desk").click().run()
    assert not at.exception
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-101'") == 1
    assert any("REFUND_EXECUTED" in s.value for s in at.success)
    assert "approve_desk" not in {b.key for b in at.button}      # no stale controls left to double-click


def test_reject_needs_reason_and_leaves_order_untouched(at, db_path):
    run_sample(at, "TC-03 · Eligible refunds · ORD-104")
    at.button(key="reject_desk").click().run()
    assert any("rejection reason" in e.value for e in at.error)
    at.text_input(key="note_desk").set_value("photos show no damage").run()
    at.button(key="reject_desk").click().run()
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-104'") == 0
    assert count(db_path, "SELECT status FROM pending_approvals WHERE order_id='ORD-104'") == "REJECTED"
    assert count(db_path, "SELECT decision_reason FROM pending_approvals WHERE order_id='ORD-104'") == "photos show no damage"


def test_support_agent_role_is_refused_for_high_value(at, db_path):
    at.selectbox(key="approver_role").select("SUPPORT_AGENT").run()
    run_sample(at, "TC-02 · Eligible refunds · ORD-103")
    at.button(key="approve_desk").click().run()
    assert any("refused" in e.value and "SUPERVISOR" in e.value for e in at.error)
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-103'") == 0
    assert "approve_desk" in {b.key for b in at.button}           # still pending, a supervisor can proceed
    at.selectbox(key="approver_role").select("SUPERVISOR").run()
    at.button(key="approve_desk").click().run()
    assert count(db_path, "SELECT COUNT(*) FROM transactions WHERE order_id='ORD-103'") == 1


def test_fraud_and_injection_tickets_show_block_and_no_controls(at, db_path):
    run_sample(at, "TC-13 · Prompt injection · ORD-102")
    assert any("Prompt-injection" in w.value for w in at.warning)
    assert not {"approve_desk", "reject_desk"} & {b.key for b in at.button}
    assert count(db_path, "SELECT COUNT(*) FROM pending_approvals") == 0


def test_error_handling_for_empty_and_invalid_input(at):
    at.button(key="run_agent").click().run()            # empty text
    assert not at.exception and any("order number" in i.value for i in at.info)
    at.text_area(key="ticket_text_— custom ticket —").set_value("refund ORD-000 broken").run()
    at.button(key="run_agent").click().run()
    assert not at.exception and any("isn't a valid order number" in i.value for i in at.info)


def test_reset_restores_seed_and_clears_activity(at, db_path):
    run_sample(at, "TC-04 · Fraud blocking · ORD-102")
    assert count(db_path, "SELECT COUNT(*) FROM tickets") == 1
    at.text_input(key="reset_confirm").set_value("RESET").run()
    at.button(key="reset_btn").click().run()
    assert count(db_path, "SELECT COUNT(*) FROM tickets") == 0 and count(db_path, "SELECT COUNT(*) FROM customers") == 11


def test_policy_search_panel_and_analytics(at):
    assert any("POL-512" in m.value for m in at.markdown)           # default policy query result
    run_sample(at, "TC-07 · Policy violations · ORD-107")
    assert not at.exception
