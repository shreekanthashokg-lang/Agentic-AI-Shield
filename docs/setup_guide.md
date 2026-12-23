# Setup guide

## Requirements
* Python 3.12 (tested on 3.12.3). Other 3.11+ versions should work but were not tested.
* No API key is needed. Internet is only needed for `pip install` (and for the optional Gemini features).

## 1. Install
```bash
git clone <your-repo-url> opspilot && cd opspilot
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pip check                       # expect: No broken requirements found.
```

## 2. Configure (optional)
`cp .env.example .env`. Defaults give the fully offline demo. Variables:

| Variable | Default | Purpose |
|---|---|---|
| `OPSPILOT_LLM_PROVIDER` | `none` | `gemini` enables LLM *suggestions* for ambiguous claim types |
| `OPSPILOT_LLM_MODEL` | `gemini-flash-latest` | verify against Google's current model list |
| `GEMINI_API_KEY` | – | only for Gemini LLM/embeddings; never commit |
| `OPSPILOT_EMBEDDING_PROVIDER` | `hashing` | `gemini` for neural embeddings (falls back to hashing on failure) |
| `QDRANT_URL` | – | external Qdrant; empty = embedded in-memory |
| `OPSPILOT_MCP_MODE` | `stdio` | `inprocess` for fast tests |
| `OPSPILOT_DB_PATH` / `OPSPILOT_CHECKPOINT_PATH` | `data/…db` | SQLite files |
| `OPSPILOT_DAMAGE_WINDOW_DAYS` / `OPSPILOT_HIGH_VALUE_THRESHOLD` | `7` / `2000` | must match `policies/*.md` (tested) |

## 3. Run
```bash
python scripts/initialize_db.py --reset       # optional; the app initialises automatically
streamlit run app.py                          # http://localhost:8501
python scripts/run_demo.py --approve          # CLI demo
```

## 4. Try it
1. **Support Desk** → pick `TC-01 · Eligible refunds · ORD-101` → *Run AI Agent*. The agent pauses with a pending approval.
2. In the sidebar choose your approver name/role, then press **APPROVE REFUND** (or **REJECT REFUND** with a reason).
3. Pick `TC-02` (ORD-103, ₹2,999): approving as `SUPPORT_AGENT` is refused server-side; switch to `SUPERVISOR`.
4. Pick `TC-04` / `TC-13`: fraud block, no approval created. Check **Database** and **Analytics** tabs.
5. Sidebar → *Reset demo data* (type `RESET`) restores the synthetic records.

## 5. Test and evaluate
```bash
pytest -q                     # 114 tests (≈15 s)
python evaluate.py            # writes eval_report.json and docs/evaluation_report.md
python evaluate.py --live-llm # optional; needs GEMINI_API_KEY; reported separately
```
Editing a policy? Restart the app (or call the `reindex_policies` tool). Keep the numbers in `policies/POL-101.md`/`POL-204.md` aligned with the two settings above; `tests/test_rag.py::test_policy_documents_match_enforced_settings` fails if they diverge.

## Troubleshooting
| Symptom | Fix |
|---|---|
| `database is locked` | Another process holds a write lock; WAL + 30 s timeout normally prevents this. Stop stray `streamlit` processes. |
| First page load takes ~3 s | The two MCP subprocesses are starting (cached afterwards). |
| Approval shows "no active agent session" | Checkpoint file was removed/reset; use *Reset demo data*. |
| Gemini falls back silently | Check the warning in the server log: missing key, quota, or retired model ID. |
