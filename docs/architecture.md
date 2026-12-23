# OpsPilot — Technical Architecture

## 1. System architecture
```mermaid
flowchart TB
  subgraph Client
    UI["Streamlit dashboard<br/>app.py"]
  end
  subgraph Agent["LangGraph agent - agent.py"]
    G["Fixed 9-node graph"]
    CP[("SQLite checkpointer")]
    G --- CP
  end
  subgraph MCP["MCP servers - stdio subprocesses"]
    DBS["mcp_db_server.py<br/>FastMCP"]
    PS["mcp_policy_server.py<br/>FastMCP"]
  end
  subgraph Data
    SQL[("SQLite: customers, orders,<br/>approvals, transactions,<br/>tickets, audit_log")]
    POLD[policies/*.md]
    QD[("Qdrant vectors")]
    BM[BM25 index]
  end
  UI -->|run ticket / resume| G
  G -->|"tool calls via McpGateway (whitelisted)"| DBS
  G -->|search_policies| PS
  DBS --> SQL
  PS --> POLD --> QD & BM
  UI -.->|read-only panels| SQL
```

## 2. Data flow for one ticket
```mermaid
sequenceDiagram
  participant C as Customer text (untrusted)
  participant A as Agent
  participant D as MCP DB server
  participant P as MCP Policy server
  participant H as Human approver
  C->>A: ticket
  A->>A: sanitise, detect injection (telemetry), extract order id / amount / claim
  A->>D: get_order_details, get_customer_history, check_fraud_status
  A->>P: search_policies (queries built from DB facts)
  A->>D: verify_order_eligibility (deterministic rules)
  A->>A: grounding check — cited policies must have been retrieved
  A->>D: prepare_refund → PENDING approval + payload hash
  A-->>H: interrupt(payload) — graph pauses
  H->>A: APPROVE / REJECT (+ name, role, reason)
  A->>D: decide_refund (role + hash checked)
  A->>D: execute_refund (revalidate everything, exactly once)
  A->>C: final response
```

## 3. Agent workflow (LangGraph)
```mermaid
flowchart LR
  S((start)) --> intake --> extract
  extract -->|order ok| lookup
  extract -->|"no, invalid or multiple id"| respond
  lookup -->|not found| respond
  lookup --> policy --> evaluate
  evaluate -->|ELIGIBLE| propose
  evaluate -->|"fraud, policy, data, duplicate"| respond
  propose -->|pending| approval
  propose -->|refused| respond
  approval -.->|"interrupt: waits for human"| human_action
  human_action -->|insufficient authority| approval
  human_action --> respond --> E((end))
```
Every node is wrapped with a timer; `proc_ms` is the sum of active compute time (human waiting time is excluded).

## 4. MCP integration
* Transport: stdio. `McpGateway` keeps one persistent `fastmcp.Client` per server on a dedicated asyncio loop thread, so synchronous code (Streamlit, LangGraph nodes, tests) can call tools.
* `inprocess` mode connects to the same `FastMCP` objects without subprocesses (fast unit tests); `stdio` is the production path and is covered by `tests/test_mcp_stdio.py` and by `evaluate.py`.
* **Tool whitelist**: only tools in `AGENT_TOOL_WHITELIST` can be called on the agent path. `reset_demo_data` and `reindex_policies` exist for the UI/admin only (`agent=False`).
* Tools never raise to the client; they return `{ok:false, error, message}`.

DB server tools: `get_customer_history`, `get_order_details`, `check_fraud_status`, `verify_order_eligibility`, `prepare_refund`, `decide_refund`, `execute_refund`, `get_transaction_history`, `get_approval`, `log_event`, `upsert_ticket`, `reset_demo_data`.
Policy server tools: `search_policies`, `get_policy`, `list_policies`, `reindex_policies`.

## 5. RAG retrieval flow
```mermaid
flowchart LR
  Q[query] --> V["embed → Qdrant cosine top-N"]
  Q --> B["tokenise → BM25 top-N"]
  Q --> X{contains POL-xxx?}
  V --> R["Reciprocal Rank Fusion<br/>score = 1/(k+rank), k=60"]
  B --> R
  X -->|yes| PIN[pin exact policy first]
  R --> M["dedupe by policy code<br/>keep best chunk"]
  PIN --> M --> OUT["top-K with code, title, text,<br/>source, ranks, scores, matched_by"]
```
Embedding providers: `hashing` (offline, default) and `gemini` (`gemini-embedding-001`). If Gemini is selected but unavailable (no key, outage, quota), `get_embedder()` logs a warning and falls back to hashing; a test simulates the outage.
The rules enforced in code (7-day window, ₹2,000 threshold) are also parsed from the retrieved policy text in a test, so editing `policies/*.md` without updating the settings fails CI.

## 6. Human approval workflow
```mermaid
stateDiagram-v2
  [*] --> PENDING: prepare_refund (eligible, no open approval)
  PENDING --> APPROVED: decide(APPROVE) role ≥ required level, hash matches
  PENDING --> REJECTED: decide(REJECT)
  APPROVED --> EXECUTED: execute_refund (revalidated, 1 txn)
  APPROVED --> INVALIDATED: revalidation fails (fraud flag, balance, tamper)
  REJECTED --> [*]
  EXECUTED --> [*]
  INVALIDATED --> [*]
```
Guarantees (each covered by a test in `tests/test_security.py` / `tests/test_agent.py`):
* No transaction without `APPROVED`; rejected approvals can never be flipped.
* `payload_hash = SHA-256(approval_id | ticket | order | customer | amount | claim)` is verified on decide **and** execute, and recomputed from the stored row (detects DB tampering).
* `UNIQUE(approval_id)` on transactions + `BEGIN IMMEDIATE` ⇒ concurrent executions yield exactly one transaction (8-thread test).
* A partial unique index allows only one open approval per order.
* Amounts are capped at the refundable balance; the customer's requested figure can only lower it.

## 7. Security model summary
| Threat | Control |
|---|---|
| Prompt injection in ticket | Ticket text yields only validated fields; fixed graph, no free-form tool selection; LLM output validated against the text |
| Fraud account refund | Deterministic block in agent, `prepare_refund`, `execute_refund` |
| Duplicate / replayed refund | Open-approval unique index, status machine, `UNIQUE(approval_id)`, replay test |
| Forged / stale approval | Payload hash + status check + live revalidation |
| Privilege escalation | Server-side role check (POL-204), tool whitelist |
| SQL injection | Parameterised queries + strict id validators (tested with a `DROP TABLE` payload) |
| Ungrounded policy claims | Citations restricted to retrieved policies; missing policy ⇒ fail closed |
| Secrets leakage | Env vars only; `.env` git-/docker-ignored; no keys in source |
