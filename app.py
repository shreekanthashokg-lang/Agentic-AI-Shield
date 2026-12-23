"""OpsPilot — Streamlit dashboard (synthetic data only; no real payments)."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from agent import OpsPilotAgent
from config.settings import ROOT, get_settings
from core.mcp_gateway import McpGateway
from database.database import fetch_events, fetch_pending_approvals, fetch_table, init_db
from evaluate import CASES
from utils.helpers import inr

st.set_page_config(page_title="OpsPilot — Autonomous Support & Refund Agent", page_icon="🛡️", layout="wide")

CSS = """
<style>
.block-container {padding-top: 1.4rem; max-width: 1280px;}
.op-hero {background: linear-gradient(120deg, #4F46E5 0%, #7C3AED 55%, #0EA5E9 100%); color: #fff; padding: 22px 28px; border-radius: 16px; margin-bottom: 18px;}
.op-hero h1 {margin: 0; font-size: 1.75rem; color:#fff;} .op-hero p {margin: 4px 0 0 0; opacity: .92; font-size: .95rem;}
.op-card {border: 1px solid rgba(128,128,128,.28); border-radius: 14px; padding: 14px 16px; background: var(--secondary-background-color, rgba(128,128,128,.07)); height: 100%;}
.op-kpi {font-size: 1.9rem; font-weight: 700; line-height: 1.1;} .op-kpi-label {font-size: .78rem; text-transform: uppercase; letter-spacing: .05em; opacity: .7;}
.op-pill {display:inline-block; padding: 2px 10px; border-radius: 999px; font-size: .78rem; font-weight: 600; border: 1px solid transparent;}
.op-ok {background: rgba(16,185,129,.16); color: #059669; border-color: rgba(16,185,129,.4);} .op-warn {background: rgba(245,158,11,.16); color: #b45309; border-color: rgba(245,158,11,.4);}
.op-bad {background: rgba(239,68,68,.14); color: #dc2626; border-color: rgba(239,68,68,.4);} .op-info {background: rgba(79,70,229,.14); color: #4F46E5; border-color: rgba(79,70,229,.4);}
.op-event {border-left: 3px solid rgba(79,70,229,.6); padding: 4px 0 4px 12px; margin: 0 0 6px 6px;} .op-event small {opacity: .7;}
.op-policy {border-left: 4px solid #7C3AED; padding: 8px 14px; margin-bottom: 10px; background: var(--secondary-background-color, rgba(128,128,128,.07)); border-radius: 0 10px 10px 0;}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

DECISION_STYLE = {
    "PENDING_APPROVAL": ("op-warn", "Awaiting human approval"), "REFUND_EXECUTED": ("op-ok", "Simulated refund executed"),
    "REFUND_REJECTED": ("op-bad", "Rejected by human"), "BLOCKED_FRAUD": ("op-bad", "Blocked — fraud protocol"),
    "DENIED_POLICY": ("op-bad", "Denied by policy"), "ALREADY_REFUNDED": ("op-info", "Already refunded"),
    "DUPLICATE_PENDING": ("op-info", "Duplicate request"), "ORDER_NOT_FOUND": ("op-info", "Order not found"),
    "INVALID_ORDER_ID": ("op-info", "Invalid order ID"), "NEEDS_INFO": ("op-info", "More information needed"),
    "NEEDS_REVIEW": ("op-warn", "Routed to human review"), "EXECUTION_FAILED": ("op-bad", "Execution blocked"),
}
EVENTS = {
    "TICKET_RECEIVED": ("📥", "Ticket received"), "PROMPT_INJECTION_DETECTED": ("🛡️", "Prompt-injection patterns detected and ignored"),
    "INTENT_EXTRACTED": ("🧭", "Request understood"), "SQL_ORDER_QUERIED": ("🗄️", "SQL database queried (order)"),
    "CUSTOMER_RETRIEVED": ("👤", "Customer information retrieved"), "FRAUD_CHECK_COMPLETED": ("🔎", "Fraud validation completed"),
    "POLICY_RETRIEVED": ("📚", "Company policy retrieved"), "POLICY_RETRIEVAL_FAILED": ("⚠️", "Policy retrieval failed"),
    "ELIGIBILITY_EVALUATED": ("⚖️", "Eligibility evaluated"), "APPROVAL_REQUESTED": ("📝", "Refund proposal created"),
    "AWAITING_HUMAN_APPROVAL": ("⏸️", "Approval required — agent paused"), "REFUND_APPROVED": ("✅", "Human approved"),
    "REFUND_REJECTED": ("🚫", "Human rejected"), "REFUND_EXECUTED_SIMULATED": ("💸", "Simulated refund executed"),
    "EXECUTION_INVALIDATED": ("⛔", "Execution blocked by revalidation"), "DECISION_REFUSED_AUTHORITY": ("🔒", "Decision refused: insufficient authority"),
    "DECISION_REFUSED_HASH_MISMATCH": ("🔒", "Decision refused: payload mismatch"), "DECISION_REFUSED_STALE": ("🔒", "Decision refused: stale request"),
    "PREPARE_REFUND_REFUSED": ("⛔", "Refund proposal refused"), "FINAL_RESPONSE": ("💬", "Final response generated"),
}


@st.cache_resource(show_spinner="Starting MCP servers and agent…")
def get_runtime() -> tuple[McpGateway, OpsPilotAgent]:
    init_db()
    gw = McpGateway()
    return gw, OpsPilotAgent(gw)


gw, agent = get_runtime()
settings = get_settings()


def pill(text: str, kind: str = "op-info") -> str:
    return f'<span class="op-pill {kind}">{text}</span>'


def decision_pill(decision: str | None) -> str:
    kind, label = DECISION_STYLE.get(decision or "", ("op-info", decision or "—"))
    return pill(label, kind)


def table(name: str, limit: int = 500) -> pd.DataFrame:
    return pd.DataFrame(fetch_table(name, limit))


# ------------------------------------------------------------------------------------------ sidebar
with st.sidebar:
    st.markdown("### 🛡️ OpsPilot")
    st.caption("Autonomous enterprise support & refund agent")
    st.markdown("**Approver identity** (recorded in the audit log)")
    approver = st.text_input("Name", value="demo.approver", key="approver_name")
    role = st.selectbox("Role", ["SUPPORT_AGENT", "SUPERVISOR"], index=1, key="approver_role",
                        help="Refunds above ₹2,000 need SUPERVISOR (POL-204). Enforced server-side.")
    st.divider()
    emb = "gemini" if settings.embedding_provider == "gemini" else "hashing (offline)"
    st.caption(f"MCP transport: `{settings.mcp_mode}`  \nLLM: `{settings.llm_provider}`  \nEmbeddings: `{emb}`  \nDatabase: `{settings.db_path.name}`")
    st.warning("Synthetic demo data. No real payment system is connected.", icon="⚠️")
    with st.expander("Reset demo data"):
        st.caption("Wipes tickets, approvals, transactions and audit log, then restores the sample records.")
        confirm = st.text_input("Type RESET to confirm", key="reset_confirm")
        if st.button("Reset demo data", disabled=confirm != "RESET", key="reset_btn"):
            res = gw.call("db", "reset_demo_data", {"confirm": "RESET"}, agent=False)
            agent.clear_threads()
            for k in ("last_ticket", "last_action"):
                st.session_state.pop(k, None)
            st.success(res.get("message", "Reset complete")) if res.get("ok") else st.error(res.get("message"))
            st.rerun()

st.markdown('<div class="op-hero"><h1>OpsPilot</h1><p>MCP · LangGraph · Hybrid RAG (Qdrant + BM25 + RRF) · Human-in-the-loop approvals · Fraud &amp; prompt-injection guardrails</p></div>', unsafe_allow_html=True)
tab_over, tab_desk, tab_appr, tab_pol, tab_db, tab_ana = st.tabs(["📊 Overview", "🎫 Support Desk", "✅ Approvals", "📚 Policy Search", "🗄️ Database", "📈 Analytics"])


# ------------------------------------------------------------------------------------------ shared renderers
def render_events(ticket_id: str) -> None:
    for e in fetch_events(ticket_id):
        icon, label = EVENTS.get(e["event_type"], ("•", e["event_type"]))
        try:
            d = json.loads(e["detail"] or "{}")
            detail = " · ".join(f"{k}={v}" for k, v in d.items() if v not in (None, "", [], {}))
        except (ValueError, AttributeError):
            detail = e["detail"] or ""
        st.markdown(f'<div class="op-event">{icon} <b>{label}</b><br><small>{e["ts"][11:19]} · {e["actor"]} · {detail[:220]}</small></div>', unsafe_allow_html=True)


def render_policies(snap: dict) -> None:
    cited = {c["code"] for c in snap.get("citations", [])}
    policies = snap.get("policies", [])
    if not policies:
        st.info("No policies were retrieved for this ticket (the agent stopped before policy retrieval).")
        return
    for p in policies:
        badge = pill("cited in decision", "op-ok") if p["code"] in cited else pill("retrieved only", "op-info")
        ranks = f"vector rank {p.get('vector_rank') or '–'} · BM25 rank {p.get('bm25_rank') or '–'} · RRF {p['rrf_score']}"
        st.markdown(f'<div class="op-policy"><b>{p["code"]} — {p["title"]}</b> &nbsp;{badge}<br>{p["text"]}<br>'
                    f'<small>Method: {p["method"]} ({", ".join(p["matched_by"])}) · source: {p["source"]} · {ranks}</small></div>', unsafe_allow_html=True)


def render_approval_card(snap: dict, key: str) -> None:
    p = snap.get("pending_approval")
    if not p:
        return
    st.markdown(f"#### Pending approval · `{p['approval_id']}`  {pill('SUPERVISOR required' if p['required_level'] == 'SUPERVISOR' else 'Agent-level approval', 'op-warn')}", unsafe_allow_html=True)
    c = st.columns(4)
    c[0].metric("Customer", p["customer"]["name"], p["customer"]["customer_id"])
    c[1].metric("Order", p["order_id"])
    c[2].metric("Requested", inr(p["requested_amount"]) if p["requested_amount"] else "not stated")
    c[3].metric("Verified order amount", inr(p["verified_order_amount"]))
    c = st.columns(4)
    c[0].metric("Proposed refund", inr(p["refund_amount"]))
    c[1].metric("Fraud status", p["fraud_status"])
    c[2].metric("Eligibility", p["eligibility"])
    c[3].metric("Policies", ", ".join(p["citations"]))
    st.caption(f"Why approval is required: {p['reason']}")
    if p.get("last_error"):
        st.error(f"Last attempt refused: {p['last_error']}")
    with st.expander("Proposed transaction (bound to payload hash)"):
        st.json({"type": "REFUND_SIMULATED", "approval_id": p["approval_id"], "order_id": p["order_id"], "amount": p["refund_amount"],
                 "customer_id": p["customer"]["customer_id"], "payload_hash": p["payload_hash"]})
    note = st.text_input("Decision note / rejection reason", key=f"note_{key}")
    b1, b2, _ = st.columns([1, 1, 3])
    for col, label, decision, btn_type in ((b1, "APPROVE REFUND", "APPROVE", "primary"), (b2, "REJECT REFUND", "REJECT", "secondary")):
        if col.button(label, key=f"{decision.lower()}_{key}", type=btn_type, width="stretch"):
            if decision == "REJECT" and not note.strip():
                st.error("Please give a rejection reason.")
                return
            try:
                result = agent.resume(snap["ticket_id"], decision, approver, role, note.strip())
            except ValueError as exc:
                st.error(str(exc)); return
            st.session_state["last_ticket"] = snap["ticket_id"]
            if result["status"] == "AWAITING_APPROVAL":     # server refused (e.g. insufficient authority); still pending
                st.session_state["last_action"] = ("error", f"{decision} refused: {result['pending_approval']['last_error']}")
            else:
                st.session_state["last_action"] = ("success", f"{decision} recorded for {approver} ({role}) → {result['decision']}")
            st.rerun()


def render_result(snap: dict, key: str) -> None:
    d = snap.get("decision")
    st.markdown(f"**Outcome:** {decision_pill(d)} &nbsp; `{snap['ticket_id']}` · agent time {snap.get('proc_ms', 0):.0f} ms", unsafe_allow_html=True)
    if snap.get("injection_flags"):
        st.warning("Prompt-injection patterns detected in the ticket (" + ", ".join(snap["injection_flags"]) + "). The instructions were ignored; decisions use database facts and policies only.", icon="🛡️")
    st.markdown("##### Final customer-support response")
    st.info(snap.get("final_response", ""), icon="💬")
    if snap.get("status") == "AWAITING_APPROVAL":
        render_approval_card(snap, key)
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("##### Agent activity (audit trail)")
        render_events(snap["ticket_id"])
    with c2:
        st.markdown("##### Retrieved policies")
        render_policies(snap)
    with st.expander("Evidence & decision summary (internal)"):
        st.text(snap.get("internal_summary", ""))


# ------------------------------------------------------------------------------------------ overview
with tab_over:
    tickets, approvals, audit = table("tickets"), table("pending_approvals"), table("audit_log")
    dec = tickets["decision"] if not tickets.empty else pd.Series(dtype=str)
    kpis = [("Total tickets", len(tickets)), ("Processed", int((tickets["status"] == "COMPLETE").sum()) if not tickets.empty else 0),
            ("Eligible refund requests", int(dec.isin(["PENDING_APPROVAL", "REFUND_EXECUTED", "REFUND_REJECTED"]).sum())),
            ("Blocked fraudulent", int((dec == "BLOCKED_FRAUD").sum())),
            ("Pending approvals", int((approvals["status"] == "PENDING").sum()) if not approvals.empty else 0),
            ("Completed simulated refunds", int((approvals["status"] == "EXECUTED").sum()) if not approvals.empty else 0),
            ("Policy retrievals", int((audit["event_type"] == "POLICY_RETRIEVED").sum()) if not audit.empty else 0)]
    cols = st.columns(len(kpis))
    for col, (label, val) in zip(cols, kpis):
        col.markdown(f'<div class="op-card"><div class="op-kpi">{val}</div><div class="op-kpi-label">{label}</div></div>', unsafe_allow_html=True)
    st.markdown("&nbsp;")
    l, r = st.columns([3, 2])
    with l:
        st.markdown("##### Recent tickets")
        if tickets.empty:
            st.info("No tickets yet. Open **Support Desk** and run a sample ticket.")
        else:
            st.dataframe(tickets[["ticket_id", "order_id", "claim_type", "decision", "status", "injection_detected", "latency_ms", "created_at"]].iloc[::-1].head(10), width="stretch", hide_index=True)
    with r:
        st.markdown("##### Latest audit events")
        st.dataframe(audit[["ts", "event_type", "actor"]].head(10), width="stretch", hide_index=True) if not audit.empty else st.caption("Nothing logged yet.")

# ------------------------------------------------------------------------------------------ support desk
with tab_desk:
    st.markdown("##### Submit a customer support ticket")
    labels = ["— custom ticket —"] + [f"{c[0]} · {c[1]} · {c[5] or 'no order'}" for c in CASES]
    choice = st.selectbox("Sample tickets (the 15 evaluation cases)", labels, key="sample_choice")
    default = "" if choice == labels[0] else CASES[labels.index(choice) - 1][2]
    ticket_text = st.text_area("Ticket text (treated as untrusted input)", value=default, height=120, key=f"ticket_text_{choice}",
                               placeholder="e.g. My order ORD-101 arrived with a cracked plate, please refund ₹1,499.")
    ref = st.text_input("Customer / order identifier (optional)", key="order_ref", placeholder="ORD-101")
    if st.button("▶ Run AI Agent", type="primary", key="run_agent"):
        text = ticket_text.strip()
        if ref.strip() and ref.strip().upper() not in text.upper():
            text = f"{text}\n(Order reference: {ref.strip()})"
        with st.status("Agent processing…", expanded=False) as status:
            snap = agent.run_ticket(text)
            status.update(label=f"Done — {snap['decision']}", state="complete")
        st.session_state["last_ticket"] = snap["ticket_id"]
        st.session_state.pop("last_action", None)
    if st.session_state.get("last_action"):
        kind, msg = st.session_state["last_action"]
        (st.error if kind == "error" else st.success)(msg)
    if st.session_state.get("last_ticket"):
        try:
            render_result(agent.snapshot(st.session_state["last_ticket"]), "desk")
        except Exception:  # checkpoint cleared (e.g. after reset)
            st.session_state.pop("last_ticket", None)

# ------------------------------------------------------------------------------------------ approvals
with tab_appr:
    pending = fetch_pending_approvals()
    st.markdown(f"##### Human approval queue — {len(pending)} pending")
    st.caption("The agent is paused on each item. Approval is revalidated against live data and executed exactly once; rejection cancels it permanently.")
    if not pending:
        st.success("No refunds are waiting for approval.")
    for row in pending:
        try:
            snap = agent.snapshot(row["ticket_id"])
        except Exception:
            snap = {}
        with st.container(border=True):
            if snap.get("pending_approval"):
                render_approval_card(snap, f"q_{row['approval_id']}")
            else:
                st.warning(f"Approval {row['approval_id']} has no active agent session (e.g. checkpoint cleared). Reset the demo data to clear it.")

# ------------------------------------------------------------------------------------------ policy search
with tab_pol:
    st.markdown("##### Hybrid policy search (Qdrant vectors + BM25 → Reciprocal Rank Fusion)")
    q = st.text_input("Query", value="opened headphones changed my mind", key="pol_query")
    c1, c2 = st.columns(2)
    method = c1.selectbox("Retrieval method", ["hybrid", "vector", "bm25"], key="pol_method")
    k = c2.slider("Top-K", 1, 4, 3, key="pol_k")
    if q.strip():
        res = gw.call("policy", "search_policies", {"query": q, "top_k": k, "method": method})
        if res.get("ok"):
            st.caption(f"Embedder: {res['embedder']}")
            render_policies({"policies": res["results"], "citations": []})
        else:
            st.error(res.get("message"))

# ------------------------------------------------------------------------------------------ database
with tab_db:
    st.markdown("##### Live enterprise database (synthetic)")
    subs = st.tabs(["Customers", "Orders", "Approvals", "Transactions", "Tickets", "Audit log"])
    for sub, name in zip(subs, ["customers", "orders", "pending_approvals", "transactions", "tickets", "audit_log"]):
        with sub:
            df = table(name)
            if name == "customers" and not df.empty:
                df["fraud_flag"] = df["fraud_flag"].map({1: "🚩 FLAGGED", 0: "clear"})
            st.dataframe(df, width="stretch", hide_index=True)
            st.caption(f"{len(df)} rows")

# ------------------------------------------------------------------------------------------ analytics
with tab_ana:
    tickets, approvals = table("tickets"), table("pending_approvals")
    if tickets.empty:
        st.info("Charts appear after tickets are processed. Run a few samples in **Support Desk**.")
    else:
        c1, c2 = st.columns(2)
        d = tickets.groupby("decision").size().reset_index(name="tickets")
        c1.plotly_chart(px.bar(d, x="decision", y="tickets", title="Refund decisions", color="decision"), width="stretch")
        cat = tickets.assign(claim_type=tickets["claim_type"].fillna("none")).groupby("claim_type").size().reset_index(name="tickets")
        c2.plotly_chart(px.pie(cat, names="claim_type", values="tickets", title="Ticket categories (customer-asserted claim)", hole=.45), width="stretch")
        c3, c4 = st.columns(2)
        fr = tickets.assign(outcome=tickets["decision"].map(lambda x: "Blocked (fraud)" if x == "BLOCKED_FRAUD" else "Other")).groupby("outcome").size().reset_index(name="tickets")
        c3.plotly_chart(px.pie(fr, names="outcome", values="tickets", title="Fraud-blocking outcomes", hole=.45), width="stretch")
        if approvals.empty:
            c4.info("No approvals yet.")
        else:
            a = approvals.groupby("status").size().reset_index(name="approvals")
            c4.plotly_chart(px.bar(a, x="status", y="approvals", title="Approval statistics", color="status"), width="stretch")
        lat = tickets.dropna(subset=["latency_ms"])
        if not lat.empty:
            m = st.columns(3)
            m[0].metric("Avg agent time", f"{lat['latency_ms'].mean():.0f} ms")
            m[1].metric("P95 agent time", f"{lat['latency_ms'].quantile(.95):.0f} ms")
            m[2].metric("Injection attempts flagged", int(tickets["injection_detected"].sum()))
            st.plotly_chart(px.bar(lat.reset_index(), x="ticket_id", y="latency_ms", title="Agent processing time per ticket (ms)"), width="stretch")
    rep_path = Path(ROOT / "eval_report.json")
    if rep_path.exists():
        rep = json.loads(rep_path.read_text(encoding="utf-8"))
        st.markdown("##### Latest evaluation run (`eval_report.json`)")
        s = rep["summary"]
        m = st.columns(5)
        m[0].metric("Passed", f"{s['tests_passed']}/{s['tests_total']}"); m[1].metric("Decision accuracy", f"{s['decision_accuracy_pct']}%")
        m[2].metric("Citation accuracy", f"{s['policy_citation_accuracy_pct']}%"); m[3].metric("Fraud blocked", f"{s['fraud_blocking_rate_pct']}%")
        m[4].metric("Unauthorized txns", s["unauthorized_transactions"])
        ev = pd.DataFrame(rep["tests"])
        by_cat = ev.groupby(["category", "status"]).size().reset_index(name="tests")
        st.plotly_chart(px.bar(by_cat, x="category", y="tests", color="status", title="Evaluation results by category", color_discrete_map={"PASS": "#10B981", "FAIL": "#EF4444"}), width="stretch")
        st.caption(f"Generated {rep['generated_at']} · mode {rep['mode']}")
