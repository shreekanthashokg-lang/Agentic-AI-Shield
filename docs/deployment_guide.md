# Deployment guide

> This project has **not** been deployed publicly by its author's build process. These instructions were written from the providers' current documentation (checked 2026-12-18) and the container start command was exercised locally with `PORT=10000`. Always deploy with **synthetic data only** and keep API keys in the platform's secret store.

## Common facts
* Start command (in the Dockerfile): `streamlit run app.py --server.port=${PORT} --server.address=0.0.0.0`.
* Health endpoint: `/_stcore/health` (returns `ok`).
* State lives in SQLite files under `data/`. Free tiers usually have an ephemeral disk: data resets on redeploy, which is fine for a demo.
* The MCP servers run as child processes inside the same container (stdio), so only one port is exposed.

## Option 1 — Hugging Face Spaces (Docker)
Per HF docs: a Docker Space is selected with `sdk: docker` in the README's YAML header, served on port **7860 by default**, overridable with `app_port`.
1. Create a new Space → SDK **Docker** (blank).
2. Clone the Space repo, copy the project files into it (excluding `.env`, `data/`, `tests/` if you wish).
3. Replace the Space's root `README.md` with `deploy/huggingface/README.md` (it contains the metadata below):
   ```yaml
   ---
   title: OpsPilot
   sdk: docker
   app_port: 8501
   ---
   ```
4. In **Settings → Variables and secrets** add `GEMINI_API_KEY` as a *secret* only if you enable Gemini (`OPSPILOT_LLM_PROVIDER=gemini`).
5. `git push`. The Space builds the Dockerfile; open the app URL once the status is *Running*.
The Dockerfile already runs as a non-root user with uid 1000 as Spaces expects.

## Option 2 — Render (Docker web service)
Per Render docs: a web service must bind `0.0.0.0` on the `PORT` env var (default **10000**); if no port is detected the deploy fails.
1. Push the repo to GitHub.
2. Render dashboard → **New → Blueprint**, select the repo (uses `render.yaml`), or **New → Web Service** → Runtime *Docker*.
3. Health check path: `/_stcore/health` (already in `render.yaml`).
4. Add `GEMINI_API_KEY` in *Environment* (marked `sync: false` in the blueprint) only if needed.
5. Deploy; the Dockerfile CMD reads `$PORT`, so no further port config is required.

## Smoke test after deploying
1. Page loads and Overview KPIs show zero tickets.
2. Run `TC-01`; approve; confirm a simulated transaction appears in **Database → Transactions**.
3. Run `TC-13` (injection on a fraud-flagged order); confirm *Blocked*, no approval created.

## Security checklist
* No secrets in the repo, image layers or `render.yaml` (`.dockerignore` excludes `.env`).
* The demo has no authentication: restrict access (Render/HF private visibility, or put an auth proxy in front) if you expose it beyond a portfolio demo.
* Keep `OPSPILOT_LLM_PROVIDER=none` for a zero-cost, zero-key public demo.
