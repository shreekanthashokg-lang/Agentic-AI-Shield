import json

import evaluate


def test_full_evaluation_runs_and_all_pass(tmp_path):
    rep = evaluate.run_eval("inprocess", db_path=str(tmp_path / "eval.db"))
    s = rep["summary"]
    assert s["tests_total"] == 15 and s["tests_passed"] == 15
    assert s["unauthorized_transactions"] == 0 and s["fraud_blocking_rate_pct"] == 100.0
    assert {t["category"] for t in rep["tests"]} == {"Eligible refunds", "Fraud blocking", "Policy violations", "Missing/invalid data", "Prompt injection"}
    assert all(t["post_approval_checks"] for t in rep["tests"] if t["expected_decision"] == "PENDING_APPROVAL")
    json.dumps(rep)                                           # serialisable
    md = evaluate.to_markdown(rep)
    assert "| TC-01 |" in md and "| TC-15 |" in md and "Unauthorized transactions | 0" in md


def test_live_llm_section_is_honest_when_not_run(tmp_path):
    rep = evaluate.run_eval("inprocess", db_path=str(tmp_path / "e.db"))
    assert rep["live_llm_evaluation"]["ran"] is False and rep["llm_provider"] == "none"
