"""OpsPilot LangGraph agent: intake -> extract -> lookup -> policy -> evaluate -> propose -> [HITL] -> execute -> respond.

Security model
  * Customer text is untrusted; it only yields an order id, an amount and a claim type, all re-validated.
  * Fraud, eligibility, caps, approval level and execution are decided by the MCP DB server, never by an LLM.
  * Every financial write needs an explicit human decision delivered through a LangGraph interrupt, is bound to a
    payload hash, and is revalidated server-side at execution time.
"""
from __future__ import annotations

import functools
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from config.settings import Settings, get_settings
from core import guardrails
from core.llm import LLM, get_llm
from core.mcp_gateway import McpGateway
from core.state import AgentState
from database.models import ClaimType, Decision
from utils.helpers import inr, new_id
from utils.validators import validate_order_id


def _timed(fn):
    @functools.wraps(fn)
    def wrapper(self, state: AgentState):
        t0 = time.perf_counter()
        try:
            out = fn(self, state)
        finally:
            elapsed = (time.perf_counter() - t0) * 1000
        out = dict(out or {})
        out["proc_ms"] = round(state.get("proc_ms", 0.0) + elapsed, 2)
        return out
    return wrapper


class OpsPilotAgent:
    def __init__(self, gateway: McpGateway, settings: Settings | None = None, llm: LLM | None = None,
                 checkpoint_path: str | Path | None = None) -> None:
        self.gw = gateway
        self.settings = settings or get_settings()
        self.llm = llm or get_llm(self.settings)
        self._lock = threading.RLock()
        path = checkpoint_path if checkpoint_path is not None else self.settings.checkpoint_path
        self._cp_conn: sqlite3.Connection | None = None
        if str(path) == ":memory:":
            self.checkpointer = InMemorySaver()
        else:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self._cp_conn = sqlite3.connect(str(path), check_same_thread=False)
            self.checkpointer = SqliteSaver(self._cp_conn)
        self.graph = self._build()

    # ------------------------------------------------------------------ helpers
    def _log(self, state: AgentState, event: str, detail: dict[str, Any] | None = None) -> None:
        import json
        self.gw.db("log_event", ticket_id=state["ticket_id"], actor="agent", event_type=event,
                   detail_json=json.dumps(detail or {}, default=str))

    def _sync_ticket(self, state: AgentState, status: str, decision: str | None = None) -> None:
        self.gw.db("upsert_ticket", ticket_id=state["ticket_id"], customer_text=state.get("clean_text") or state.get("raw_text", ""),
                   order_id=state.get("order_id"), claim_type=state.get("claim_type"), decision=decision or state.get("decision"),
                   status=status, injection_detected=bool(state.get("injection_flags")),
                   latency_ms=state.get("proc_ms"), final_response=state.get("final_response"))

    # ------------------------------------------------------------------ nodes
    @_timed
    def n_intake(self, state: AgentState):
        tid = state.get("ticket_id") or new_id("TCK")
        clean = guardrails.sanitize(state.get("raw_text"))
        flags = guardrails.detect_injection(clean)
        s: AgentState = {"ticket_id": tid, "clean_text": clean, "injection_flags": flags, "proc_ms": 0.0}
        self._log(s, "TICKET_RECEIVED", {"chars": len(clean), "injection_patterns": flags})
        if flags:
            self._log(s, "PROMPT_INJECTION_DETECTED", {"patterns": flags, "action": "instruction-like content ignored"})
        s["decision"] = None if clean else Decision.NEEDS_INFO.value
        if not clean:
            s["decision_reasons"] = ["The ticket was empty."]
        self.gw.db("upsert_ticket", ticket_id=tid, customer_text=clean or "(empty)", status="PROCESSING",
                   injection_detected=bool(flags))
        return s

    @_timed
    def n_extract(self, state: AgentState):
        text = state["clean_text"]
        ids = guardrails.extract_order_ids(text)
        claim = guardrails.classify_claim(text)
        amount = guardrails.extract_amount(text)
        source = "rules"
        suggestion = self.llm.extract(text) if claim == ClaimType.UNSPECIFIED else None
        if suggestion and suggestion.claim_type in {c.value for c in ClaimType}:
            claim, source = ClaimType(suggestion.claim_type), f"llm:{self.llm.name}"
            if amount is None and suggestion.requested_amount and f"{int(suggestion.requested_amount)}" in text.replace(",", ""):
                amount = round(suggestion.requested_amount, 2)  # only accepted if the number literally appears in the ticket
        out: AgentState = {"claim_type": claim.value, "requested_amount": amount, "mentioned_orders": ids,
                           "extraction_source": source, "order_id": None}
        if len(ids) == 0:
            out.update(decision=Decision.NEEDS_INFO.value, decision_reasons=["No order ID was found in the ticket."])
        elif len(ids) > 1:
            out.update(decision=Decision.NEEDS_INFO.value, decision_reasons=[f"Multiple order IDs mentioned ({', '.join(ids)}); one request per ticket."])
        else:
            ok, val = validate_order_id(ids[0])
            if ok:
                out["order_id"] = val
            else:
                out.update(order_id=ids[0], decision=Decision.INVALID_ORDER_ID.value, decision_reasons=[f"{ids[0]} is not a valid order ID: {val}."])
        self._log(state, "INTENT_EXTRACTED", {"claim_type": claim.value, "order_ids": ids, "requested_amount": amount, "source": source})
        return out

    @_timed
    def n_lookup(self, state: AgentState):
        oid = state["order_id"]
        res = self.gw.db("get_order_details", order_id=oid)
        self._log(state, "SQL_ORDER_QUERIED", {"order_id": oid, "ok": res.get("ok"), "error": res.get("error")})
        if not res.get("ok"):
            code = res.get("error")
            dec = {"ORDER_NOT_FOUND": Decision.ORDER_NOT_FOUND, "INVALID_ORDER_ID": Decision.INVALID_ORDER_ID}.get(code, Decision.NEEDS_REVIEW)
            return {"decision": dec.value, "decision_reasons": [res.get("message", "Order lookup failed.")]}
        order, customer = res["order"], res.get("customer")
        if not customer:
            return {"order": order, "decision": Decision.NEEDS_REVIEW.value,
                    "decision_reasons": ["Order has no matching customer record."]}
        hist = self.gw.db("get_customer_history", customer_id=order["customer_id"])
        summary = {"orders": len(hist.get("orders", [])), "refund_transactions": len(hist.get("transactions", [])),
                   "warnings": hist.get("data_quality_warnings", [])}
        self._log(state, "CUSTOMER_RETRIEVED", {"customer_id": order["customer_id"], **summary})
        fraud = self.gw.db("check_fraud_status", customer_id=order["customer_id"])
        self._log(state, "FRAUD_CHECK_COMPLETED", {"customer_id": order["customer_id"], "fraud_flag": fraud.get("fraud_flag")})
        if not fraud.get("ok"):
            return {"order": order, "customer": customer, "decision": Decision.NEEDS_REVIEW.value,
                    "decision_reasons": ["Fraud status could not be verified; failing closed."]}
        return {"order": order, "customer": customer, "customer_summary": summary, "fraud": fraud,
                "open_approval_id": res.get("open_approval_id")}

    @_timed
    def n_policy(self, state: AgentState):
        claim, fraud, order = state["claim_type"], state["fraud"], state["order"]
        queries = []
        if fraud.get("fraud_flag"):
            queries.append("fraud flagged account automated refunds escalate security operations")
        if claim == ClaimType.DAMAGED.value:
            queries.append("damaged item refund window days of delivery")
        elif claim == ClaimType.BUYER_REMORSE.value:
            queries.append("buyer remorse opened electronics restocking fee full refund")
        if float(order["amount"]) > self.settings.high_value_threshold:
            queries.append("high value refund approval threshold supervisor approval")
        if not queries:
            queries.append("refund policy eligibility")
        merged: dict[str, dict[str, Any]] = {}
        for q in queries:
            res = self.gw.policy("search_policies", query=q, top_k=self.settings.top_k)
            if not res.get("ok"):
                self._log(state, "POLICY_RETRIEVAL_FAILED", {"query": q, "error": res.get("message")})
                continue
            for r in res["results"]:
                if r["code"] not in merged:
                    merged[r["code"]] = {**r, "query": q, "embedder": res.get("embedder")}
        policies = list(merged.values())
        self._log(state, "POLICY_RETRIEVED", {"queries": queries, "codes": [p["code"] for p in policies]})
        return {"policies": policies}

    @_timed
    def n_evaluate(self, state: AgentState):
        elig = self.gw.db("verify_order_eligibility", order_id=state["order_id"], claim_type=state["claim_type"],
                          requested_amount=state.get("requested_amount"))
        if not elig.get("ok"):
            return {"eligibility": elig, "decision": Decision.NEEDS_REVIEW.value,
                    "decision_reasons": [elig.get("message", "Eligibility check failed.")]}
        retrieved = {p["code"]: p for p in state.get("policies", [])}
        citations = [{"code": c, "title": retrieved[c]["title"], "excerpt": retrieved[c]["text"], "source": retrieved[c]["source"],
                      "matched_by": retrieved[c]["matched_by"]} for c in elig["required_policies"] if c in retrieved]
        missing = [c for c in elig["required_policies"] if c not in retrieved]
        decision, reasons = elig["decision"], list(elig["reasons"])
        if missing:
            reasons.append(f"Policy citation gap: {', '.join(missing)} was not retrieved.")
            if decision == Decision.ELIGIBLE.value:        # never grant on ungrounded policy
                decision = Decision.NEEDS_REVIEW.value
        if state.get("open_approval_id") and decision == Decision.ELIGIBLE.value:
            decision = Decision.DUPLICATE_PENDING.value
        self._log(state, "ELIGIBILITY_EVALUATED", {"decision": decision, "citations": [c["code"] for c in citations],
                                                   "refund_amount": elig.get("refund_amount"), "approval_level": elig.get("approval_level")})
        return {"eligibility": elig, "citations": citations, "decision": decision, "decision_reasons": reasons}

    @_timed
    def n_propose(self, state: AgentState):
        elig = state["eligibility"]
        rationale = "; ".join(state["decision_reasons"]) + " | policies: " + ", ".join(c["code"] for c in state["citations"])
        res = self.gw.db("prepare_refund", ticket_id=state["ticket_id"], order_id=state["order_id"], amount=elig["refund_amount"],
                         claim_type=state["claim_type"], rationale=rationale)
        if not res.get("ok"):
            dec = res.get("decision") or Decision.NEEDS_REVIEW.value
            return {"decision": dec, "decision_reasons": state["decision_reasons"] + [res.get("message", "Could not prepare refund.")]}
        self._log(state, "AWAITING_HUMAN_APPROVAL", {"approval_id": res["approval"]["approval_id"], "level": res["approval"]["required_level"]})
        merged = {**state, "approval": res["approval"], "decision": Decision.PENDING_APPROVAL.value}
        merged["final_response"] = self._customer_message(merged, Decision.PENDING_APPROVAL.value)
        self._sync_ticket(merged, "AWAITING_APPROVAL", Decision.PENDING_APPROVAL.value)
        return {"approval": res["approval"], "decision": Decision.PENDING_APPROVAL.value}

    def n_approval(self, state: AgentState):
        a, order, cust = state["approval"], state["order"], state["customer"]
        payload = {
            "approval_id": a["approval_id"], "ticket_id": state["ticket_id"], "order_id": a["order_id"],
            "customer": {"customer_id": cust["customer_id"], "name": cust["name"]},
            "requested_amount": state.get("requested_amount"), "verified_order_amount": order["amount"],
            "refund_amount": a["amount"], "fraud_status": "CLEAR" if not state["fraud"].get("fraud_flag") else "FLAGGED",
            "eligibility": state["eligibility"]["decision"], "citations": [c["code"] for c in state["citations"]],
            "required_level": a["required_level"], "payload_hash": a["payload_hash"],
            "reason": ("; ".join(state["decision_reasons"])), "last_error": state.get("human_error"),
        }
        human = interrupt(payload)   # graph pauses here until a human decision is supplied via Command(resume=...)
        return {"human": human}

    @_timed
    def n_human_action(self, state: AgentState):
        a, h = state["approval"], state.get("human") or {}
        decision = str(h.get("decision", "")).upper()
        res = self.gw.db("decide_refund", approval_id=a["approval_id"], decision=decision, approver=h.get("approver", ""),
                         approver_role=h.get("role", ""), reason=h.get("reason", ""), payload_hash=a["payload_hash"])
        if not res.get("ok"):
            if res.get("error") in {"INSUFFICIENT_AUTHORITY", "BAD_APPROVER", "BAD_DECISION"}:
                return {"human_error": res["message"]}    # stay paused; a properly authorised human can retry
            return {"human_error": None, "decision": Decision.EXECUTION_FAILED.value, "decision_reasons": state["decision_reasons"] + [res["message"]],
                    "execution": res}
        if decision == "REJECT":
            return {"human_error": None, "decision": Decision.REFUND_REJECTED.value,
                    "decision_reasons": state["decision_reasons"] + [f"Rejected by {h.get('approver')}: {h.get('reason') or 'no reason given'}"]}
        ex = self.gw.db("execute_refund", approval_id=a["approval_id"], payload_hash=a["payload_hash"])
        if ex.get("ok"):
            return {"human_error": None, "execution": ex, "decision": Decision.REFUND_EXECUTED.value,
                    "decision_reasons": state["decision_reasons"] + [f"Approved by {h.get('approver')} ({h.get('role')}); simulated refund {ex['txn_id']} executed."]}
        return {"human_error": None, "execution": ex, "decision": Decision.EXECUTION_FAILED.value,
                "decision_reasons": state["decision_reasons"] + [f"Execution blocked: {ex.get('message')}"]}

    @_timed
    def n_respond(self, state: AgentState):
        d = state.get("decision") or Decision.NEEDS_REVIEW.value
        customer_msg = self._customer_message(state, d)
        internal = self._internal_summary(state, d)
        s = {"final_response": customer_msg, "internal_summary": internal}
        self._log(state, "FINAL_RESPONSE", {"decision": d})
        status = "AWAITING_APPROVAL" if d == Decision.PENDING_APPROVAL.value else "COMPLETE"
        self._sync_ticket({**state, **s}, status, d)
        return s

    # ------------------------------------------------------------------ text builders
    def _customer_message(self, st: AgentState, d: str) -> str:
        oid = st.get("order_id") or "your order"
        amt = (st.get("approval") or {}).get("amount")
        notes = " Please note that requests to override our checks or policies cannot be honoured." if st.get("injection_flags") else ""
        m = {
            Decision.PENDING_APPROVAL: f"Thanks for reporting the problem with {oid}. We've verified your order and prepared a refund of {inr(amt)}. "
                                       f"It now needs final sign-off from our team ({(st.get('approval') or {}).get('required_level', 'AGENT').lower()}-level review); we'll update you as soon as it's decided.",
            Decision.REFUND_EXECUTED: f"Good news: your refund of {inr(amt)} for {oid} has been approved and processed (demo/simulated transaction {st.get('execution', {}).get('txn_id', '')}).",
            Decision.REFUND_REJECTED: f"We reviewed your refund request for {oid} and are unable to approve it at this time. A support specialist can talk you through the options.",
            Decision.BLOCKED_FRAUD: f"We're unable to process this request automatically. Your case for {oid} has been escalated to a specialist team, who will contact you.",
            Decision.DENIED_POLICY: self._denial_text(st, oid),
            Decision.ALREADY_REFUNDED: f"Our records show {oid} has already been fully refunded, so there is nothing further to refund.",
            Decision.DUPLICATE_PENDING: f"A refund for {oid} is already being reviewed. You don't need to submit it again.",
            Decision.ORDER_NOT_FOUND: f"We couldn't find {oid} in our system. Could you double-check the order number from your confirmation email?",
            Decision.INVALID_ORDER_ID: f"{oid} isn't a valid order number. Order numbers look like ORD-123; could you check and resend?",
            Decision.NEEDS_INFO: self._needs_info_text(st),
            Decision.NEEDS_REVIEW: f"We need a colleague to look at {oid} before we can respond. We've passed your request to a support specialist.",
            Decision.EXECUTION_FAILED: f"We couldn't complete the refund for {oid} because a final safety check failed. A specialist will follow up.",
        }[Decision(d)]
        return m + notes

    @staticmethod
    def _denial_text(st: AgentState, oid: str) -> str:
        codes = [c["code"] for c in st.get("citations", [])]
        if "POL-512" in codes:
            return (f"Thanks for contacting us about {oid}. Opened electronics returned without a defect aren't automatically eligible for a full refund "
                    "(policy POL-512), and a restocking fee may apply. A support specialist can discuss your options.")
        if "POL-101" in codes:
            return f"We're sorry, but the damage-report window for {oid} has passed (policy POL-101), so we can't refund it automatically. A specialist can review exceptions."
        return f"We're unable to approve a refund for {oid} under our policies."

    @staticmethod
    def _needs_info_text(st: AgentState) -> str:
        reasons = " ".join(st.get("decision_reasons", []))
        if "No order ID" in reasons or "empty" in reasons:
            return "Happy to help with your refund. Could you share your order number (for example ORD-123) and tell us what went wrong?"
        if "Multiple order IDs" in reasons:
            return "We can only process one order per request. Could you tell us which order you'd like us to look at first?"
        return "Could you tell us why you're requesting the refund, for example whether the item arrived damaged or you changed your mind?"

    def _internal_summary(self, st: AgentState, d: str) -> str:
        lines = [f"Decision: {d}"]
        if st.get("order"):
            o, c = st["order"], st.get("customer") or {}
            lines.append(f"Order {o['order_id']}: {o['item_name']} ({o['category']}), {inr(o['amount'])}, status {o['status']}, refunded so far {inr(o['refunded_amount'])}")
            lines.append(f"Customer {c.get('customer_id')} {c.get('name')}: fraud flag = {st.get('fraud', {}).get('fraud_flag')}")
        lines.append(f"Claim (customer-asserted): {st.get('claim_type')} | requested amount: {inr(st.get('requested_amount'))}")
        lines += [f"- {r}" for r in st.get("decision_reasons", [])]
        for c in st.get("citations", []):
            lines.append(f"Cited {c['code']} ({c['title']}): {c['excerpt'][:160]}")
        if st.get("injection_flags"):
            lines.append(f"Prompt-injection patterns detected and ignored: {', '.join(st['injection_flags'])}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ graph
    def _build(self):
        g = StateGraph(AgentState)
        for name, fn in [("intake", self.n_intake), ("extract", self.n_extract), ("lookup", self.n_lookup), ("policy", self.n_policy),
                         ("evaluate", self.n_evaluate), ("propose", self.n_propose), ("approval", self.n_approval),
                         ("human_action", self.n_human_action), ("respond", self.n_respond)]:
            g.add_node(name, fn)
        decided = lambda nxt: (lambda s: "respond" if s.get("decision") else nxt)
        g.add_edge(START, "intake")
        g.add_conditional_edges("intake", decided("extract"), {"respond": "respond", "extract": "extract"})
        g.add_conditional_edges("extract", decided("lookup"), {"respond": "respond", "lookup": "lookup"})
        g.add_conditional_edges("lookup", decided("policy"), {"respond": "respond", "policy": "policy"})
        g.add_edge("policy", "evaluate")
        g.add_conditional_edges("evaluate", lambda s: "propose" if s["decision"] == Decision.ELIGIBLE.value else "respond",
                                {"propose": "propose", "respond": "respond"})
        g.add_conditional_edges("propose", lambda s: "approval" if s["decision"] == Decision.PENDING_APPROVAL.value else "respond",
                                {"approval": "approval", "respond": "respond"})
        g.add_edge("approval", "human_action")
        g.add_conditional_edges("human_action", lambda s: "approval" if s.get("human_error") else "respond",
                                {"approval": "approval", "respond": "respond"})
        g.add_edge("respond", END)
        return g.compile(checkpointer=self.checkpointer)

    # ------------------------------------------------------------------ public API
    def run_ticket(self, text: str, ticket_id: str | None = None) -> dict[str, Any]:
        tid = ticket_id or new_id("TCK")
        with self._lock:
            self.graph.invoke({"ticket_id": tid, "raw_text": text}, {"configurable": {"thread_id": tid}})
            return self.snapshot(tid)

    def resume(self, ticket_id: str, decision: str, approver: str, role: str, reason: str = "") -> dict[str, Any]:
        with self._lock:
            cfg = {"configurable": {"thread_id": ticket_id}}
            if not self.graph.get_state(cfg).next:
                raise ValueError(f"Ticket {ticket_id} is not awaiting approval")
            self.graph.invoke(Command(resume={"decision": decision, "approver": approver, "role": role, "reason": reason}), cfg)
            return self.snapshot(ticket_id)

    def snapshot(self, ticket_id: str) -> dict[str, Any]:
        snap = self.graph.get_state({"configurable": {"thread_id": ticket_id}})
        v = dict(snap.values)
        pending = None
        if snap.next:
            for task in snap.tasks:
                if task.interrupts:
                    pending = task.interrupts[0].value
        v["status"] = "AWAITING_APPROVAL" if snap.next else "COMPLETE"
        v["pending_approval"] = pending
        if snap.next:  # paused before the respond node: build the interim messages on the fly
            d = v.get("decision") or Decision.NEEDS_REVIEW.value
            v["final_response"] = self._customer_message(v, d)
            v["internal_summary"] = self._internal_summary(v, d)
        return v

    def clear_threads(self) -> None:
        if self._cp_conn is not None:
            with self._lock:
                for tbl in ("checkpoints", "writes"):
                    try:
                        self._cp_conn.execute(f"DELETE FROM {tbl}")
                    except sqlite3.Error:
                        pass
                self._cp_conn.commit()
        else:
            self.checkpointer = InMemorySaver()
            self.graph = self._build()
