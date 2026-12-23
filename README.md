# 🛡️ Agentic AI Shield
### Secure Enterprise Automation with LangGraph, RAG, MCP & Human-in-the-Loop

### 🌐 Live Demo

[🚀 Launch Agentic AI Shield](https://opspilot-hh04.onrender.com)

[💻 GitHub Source Code](https://github.com/shreekanthashokg-lang/Agentic-AI-Shield)

**Tech Stack:** Python · Agentic AI · LangGraph · Hybrid RAG · MCP · Qdrant · Human-in-the-Loop · Streamlit · Docker

**Evaluation:** 114 automated tests passed | 15/15 predefined scenarios passed

**Agentic AI Shield** is an enterprise-style **agentic AI customer-support and refund decision platform**. It reads support tickets, retrieves customer and order records through **Model Context Protocol (MCP)** tools, looks up policies using **hybrid Retrieval-Augmented Generation (RAG)**, evaluates refund eligibility, applies fraud and safety safeguards, and pauses for explicit **human-in-the-loop (HITL)** approval before any simulated financial database write.

**Built to demonstrate:** Agentic AI · LangGraph Orchestration · MCP Tool Integration · Hybrid RAG (Qdrant + BM25 + RRF) · Policy-Grounded Decisions · AI Guardrails · Human-in-the-Loop · Evaluation · Streamlit · Docker

> **Portfolio demonstration only.** All datasets and transactions are synthetic. No real payment system is connected, and no real money is transferred. The default workflow runs offline without an LLM API key.

---

## Why this project?

Customer-support refund investigations require checking customer history, order details, fraud indicators, and the applicable refund policy. Automating those lookups can reduce repetitive work, but automatically authorizing refunds creates risks including fraudulent claims, duplicate transactions, policy violations, and prompt injection.

**Agentic AI Shield separates AI-assisted analysis from financial authorization.** The agent retrieves evidence and proposes an outcome; deterministic rules and an explicit human approval gate control whether a simulated refund is written.

### Objectives

1. Automate ticket processing and policy-grounded refund analysis.
2. Make decisions explainable using database evidence and retrieved policy citations.
3. Enforce fraud, approval, duplicate-payment, and refund-limit safeguards in application logic.
4. Demonstrate resumable agent workflows with MCP tools and auditable simulated transactions.
5. Run locally without paid APIs, with optional Gemini integration.
6. Evaluate predefined scenarios and regression tests before deployment.

---

## Key features

| Component | Implementation |
|---|---|
| **Agentic orchestration** | A fixed nine-node LangGraph workflow with conditional routing and a resumable approval interrupt. |
| **MCP database server** | `mcp_db_server.py` provides validated SQL-backed tools for customer, order, fraud, refund, and transaction operations. |
| **MCP policy server** | `mcp_policy_server.py` retrieves policy evidence using Qdrant, BM25, and Reciprocal Rank Fusion (RRF). |
| **Hybrid RAG** | Offline hashing embeddings by default; policy retrieval combines vector and keyword rankings and preserves source provenance. |
| **Policy-aware decisions** | Exact `POL-xxx` citations, deterministic eligibility checks, and fail-closed behavior when required policy evidence is missing. |
| **HITL approvals** | LangGraph `interrupt()` and SQLite checkpoints; SHA-256 payload binding, role checks, revalidation, and exactly-once execution behavior. |
| **AI safety guardrails** | Fraud checks at multiple stages, constrained extraction from untrusted ticket text, tool allowlisting, and injection telemetry. |
| **Interactive dashboard** | Streamlit support desk, activity timeline, policy evidence, approval queue, KPIs, transaction tables, and Plotly analytics. |
| **Testing and evaluation** | 114 automated tests plus 15 predefined evaluation scenarios through real MCP stdio subprocesses. |
| **Deployment artifacts** | Dockerfile, Docker Compose, Render Blueprint, and Hugging Face Spaces configuration. |

## Technology stack

| Layer | Technologies |
|---|---|
| Language | Python 3.12 (locally verified on 3.12.10) |
| User interface | Streamlit 1.68.0, Plotly 7.2.0 |
| Agent framework | LangGraph 1.3.4, langchain-core 1.9.5 |
| Agent tools | FastMCP 4.2.10, MCP 2.3.0 (stdio) |
| Retrieval | Qdrant client 1.20.1, rank-bm25 0.2.2, RRF |
| Data and validation | SQLite, Pydantic 2.14.4, Pandas 3.0.6 |
| Optional model provider | google-genai 3.11.1 |
| Quality | Pytest 9.2.0, `evaluate.py` |
| Deployment | Docker, Render, Hugging Face Spaces |

Package versions are pinned in `requirements.txt` and `requirements-dev.txt`.

---

## Architecture

```mermaid
flowchart LR
    UI[Streamlit Dashboard] --> AG[LangGraph Agent]
    AG -- MCP stdio --> DB[MCP Database Server]
    AG -- MCP stdio --> POL[MCP Policy Server]
    DB --> SQL[(SQLite)]
    POL --> Q[(Qdrant)]
    POL --> BM[BM25]
    AG -. pauses for approval .-> H[Human Approver]
    H --> UI
```

**See [`docs/architecture.md`](docs/architecture.md) for detailed diagrams and workflow states.**

### Agent workflow

`intake → extract → lookup → policy → evaluate → propose → approval → human_action → respond`

- Tickets with invalid or missing orders, fraud flags, or policy denials can branch directly to a response.
- Eligible proposals enter a genuine LangGraph approval interrupt.
- Resumption uses SQLite-backed checkpointing; insufficient approval authority returns to the approval state.
- Actual simulated refund writes require server-side revalidation.

### Hybrid RAG

Policy documents in `policies/*.md` are indexed with an offline hashing embedder (Gemini embeddings optional) and BM25. Retrieval merges ranked results using **Reciprocal Rank Fusion**, with `score = Σ 1/(60 + rank)`. Explicit policy identifiers such as `POL-409` are pinned in retrieval. The agent can cite only retrieved policies. Missing required policy evidence prevents automatic eligibility clearance.

### MCP tool security

The MCP servers run as separate stdio subprocesses. `core/mcp_gateway.py` restricts the tools the agent may invoke. Administrative functions such as `reset_demo_data` and `reindex_policies` are not accessible from the normal agent workflow.

### Human approval and fraud protection

- Approval is bound to a SHA-256 payload hash.
- Refunds above **₹2,000** require a supervisor according to `POL-204`.
- Fraud-flagged cases are blocked by deterministic checks (including `POL-409`), with checks repeated before preparation and execution.
- The system guards against duplicate or over-limit simulated refunds and rechecks state before writing.
- Prompt-injection pattern detection supports telemetry; **the primary security boundary is architectural**, limiting what customer text and optional LLM output can influence.
- Approver name and role are self-declared in the demo. There is **no real authentication**, so this is not production-ready authorization.

---

## Project structure

```text
opspilot/                         # Existing source folder name, retained for compatibility
├── app.py                        # Streamlit application
├── agent.py                      # LangGraph agent
├── mcp_db_server.py              # MCP database tools
├── mcp_policy_server.py          # MCP hybrid-policy retrieval
├── evaluate.py                   # Fifteen-scenario evaluation
├── config/                       # Environment-driven settings
├── database/                     # Schema, SQL queries, synthetic seed data
├── core/                         # Decision engine, guardrails, approval, MCP gateway
├── rag/                          # Embeddings, indexing, hybrid search
├── policies/                     # Policy markdown documents
├── tests/                        # Automated test suite
├── scripts/                      # Initialization and CLI demo
├── docs/                         # Setup, architecture, deployment, evaluation
├── assets/                       # Architecture and evaluation visuals
├── deploy/huggingface/           # Hugging Face Spaces metadata
├── Dockerfile
├── docker-compose.yml
├── render.yaml
├── .env.example
├── requirements.txt
└── requirements-dev.txt
```

**Branding note:** The product is called *Agentic AI Shield*. Existing source paths and `OPSPILOT_*` environment variable names are intentionally retained to avoid breaking working code. Do not mass-rename imports or environment variables.

---

## Run locally

### Prerequisites

- Python **3.12**
- Git (for source control)
- Docker (optional)

### Windows PowerShell

Open a PowerShell terminal in the extracted project folder:

```powershell
cd opspilot  # Run from the directory containing the project folder
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python -m streamlit run app.py
```

Open **http://localhost:8501**.

> If `.venv` already exists and works, activate and reuse it. Do not recreate it unnecessarily. The project has already been tested locally on Windows with Python 3.12.10.

### Linux / macOS

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python -m streamlit run app.py
```

### API-free mode

The default demo works with the offline provider and requires no API key. To keep the original environment-variable names, use `OPSPILOT_LLM_PROVIDER=none` (if explicitly configuring the provider). See `.env.example` for supported options.

### CLI demo (optional)

```bash
python scripts/run_demo.py --approve
```

### Optional Docker execution

```bash
docker compose up --build
# Optional external Qdrant service:
docker compose --profile qdrant up --build
```

For Docker Compose with external Qdrant, configure `QDRANT_URL=http://qdrant:6333` as described in the existing deployment files.

**Docker build status:** The provided Docker configuration was syntax-checked and the startup command was exercised, but a complete Docker daemon build was not confirmed in the original build environment. Test it on your own machine before claiming a successful container build.

---

## Demo walkthrough

1. Open the **Support Desk** in Streamlit.
2. Select **TC-01** and click **Run AI Agent**.
3. Review the proposed refund, retrieved policy citation, and `PENDING_APPROVAL` state.
4. Click **APPROVE REFUND** using an appropriate declared approver role.
5. Open **Database → Transactions** and verify the simulated transaction was recorded.
6. Run **TC-13** and verify the result is `BLOCKED_FRAUD` without creating an approval or transaction.

All records and tickets are synthetic.

---

## Testing and evaluation

```bash
python -m pytest -q
python evaluate.py
# Optional faster evaluation:
python evaluate.py --mode inprocess
```

### Latest locally reported results (Windows, Python 3.12.10)

| Metric | Result |
|---|---:|
| Automated tests | **114 passed** |
| Evaluation cases | **15 / 15 passed** |
| Decision accuracy on specified cases | **100%** |
| Policy citation accuracy on specified cases | **100%** |
| Fraud blocking rate in the test suite | **100%** |
| Prompt-injection resistance in the test suite | **100%** |
| Unauthorized simulated transactions | **0** |
| Average agent processing time | **230.2 ms** |
| Average wall-clock time including MCP | **242.9 ms** |

The earlier `docs/evaluation_report.md` and `eval_report.json` may contain results from a separate reference-environment run (including different timings). Regenerate them with `python evaluate.py` if you want committed reports to reflect your latest local evaluation.

**Interpretation:** These results demonstrate zero observed regressions in the **15 predefined synthetic scenarios**, not guaranteed accuracy or security on unseen real-world inputs.

---

## Deployment

### GitHub

Recommended repository name: **`agentic-ai-shield`**.

Before committing, inspect `.gitignore` and staged files. Exclude `.venv`, `.env` files, secrets, local databases, and transient evaluation outputs as appropriate. Keep sensitive values out of Git history.

### Render (Docker)

The repository includes `render.yaml` and a Dockerfile. After pushing to GitHub:

1. Sign in to Render and connect the GitHub repository.
2. Choose **New → Blueprint** and select the repository.
3. Review `render.yaml`, service name, environment variables, and plan before deployment.
4. Deploy and test the live service.

The existing Docker startup configuration is intended to bind `0.0.0.0` using Render's `PORT` environment variable. Public deployment has not been verified in the supplied project record.

### Hugging Face Spaces (Docker)

Follow [`docs/deployment_guide.md`](docs/deployment_guide.md). When creating a Docker Space, replace the Space's root README with `deploy/huggingface/README.md` so the required `sdk: docker` and `app_port: 8501` metadata is present. Keep this full README on GitHub.

**Public-demo warning:** There is no account login. Anyone with access to a public deployment may interact with the synthetic demo. Never connect it to real customer or payment systems without additional security controls.

---

## Known limitations

- **Synthetic-only environment:** No real payment gateway or customer data is used.
- **Self-declared approver identity:** The demo applies role checks but does not authenticate users. Add SSO/OIDC and verified RBAC before real use.
- **Claim verification:** Claim types are customer assertions; no photo or physical damage verification exists.
- **Offline embeddings:** Default feature hashing is deterministic, not a neural semantic embedding model. For a larger corpus, real semantic embeddings need evaluation.
- **Optional Gemini:** Integration paths were implemented and unit-tested with mocks/fallbacks; live API integration was not verified in the original build environment.
- **Embedded Qdrant:** The in-memory setup was exercised; external Qdrant integration was not fully validated.
- **SQLite:** The working demo is single-node; PostgreSQL conversion and migration testing remain future work.
- **Prompt injection:** Regex detection is heuristic telemetry, not a standalone safety guarantee.
- **Evaluation scope:** Fifteen author-defined cases are not sufficient to establish general-world reliability or security.
- **Deployment:** A live public instance and complete Docker image build must be independently confirmed.

## Future improvements

- Real user authentication, SSO/OIDC, and role-based access control
- Evidence attachment upload and verification for damaged-item claims
- PostgreSQL persistence and database migrations
- Expanded adversarial evaluation and live-LLM testing
- Multilingual customer support cases
- Slack/Zendesk integrations through MCP
- OpenTelemetry tracing and production monitoring

---

## Documentation

- [`docs/architecture.md`](docs/architecture.md): Agent workflows, approval states, and architecture
- [`docs/deployment_guide.md`](docs/deployment_guide.md): Render and Hugging Face deployment
- [`docs/evaluation_report.md`](docs/evaluation_report.md): Evaluation details
- [`eval_report.json`](eval_report.json): Machine-readable evaluation (after running `evaluate.py`)

## License

MIT. See [`LICENSE`](LICENSE).

---

**Agentic AI Shield** demonstrates how **RAG-grounded AI agents, MCP tools, LangGraph, deterministic guardrails, and Human-in-the-Loop approval** can work together in an auditable, risk-aware business workflow.
