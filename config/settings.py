"""Central configuration. Everything is read from environment variables (or a local .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (never overrides variables that are already set)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    db_path: Path
    policies_dir: Path
    checkpoint_path: Path
    mcp_mode: str                 # "stdio" (real subprocess servers) | "inprocess" (tests)
    llm_provider: str             # "none" (deterministic, default) | "gemini"
    llm_model: str
    embedding_provider: str       # "hashing" (offline) | "gemini"
    embedding_model: str
    embedding_dim: int
    gemini_api_key: str | None
    qdrant_url: str | None        # e.g. http://localhost:6333 ; None => embedded in-memory Qdrant
    rrf_k: int
    top_k: int
    # Enterprise rules enforced server-side. policies/*.md must stay consistent (tested).
    damage_window_days: int
    high_value_threshold: float


def get_settings() -> Settings:
    """Read settings fresh each call so tests can override environment variables."""
    env = os.environ.get
    return Settings(
        db_path=Path(env("OPSPILOT_DB_PATH", str(ROOT / "data" / "opspilot.db"))),
        policies_dir=Path(env("OPSPILOT_POLICIES_DIR", str(ROOT / "policies"))),
        checkpoint_path=Path(env("OPSPILOT_CHECKPOINT_PATH", str(ROOT / "data" / "checkpoints.db"))),
        mcp_mode=env("OPSPILOT_MCP_MODE", "stdio"),
        llm_provider=env("OPSPILOT_LLM_PROVIDER", "none").lower(),
        llm_model=env("OPSPILOT_LLM_MODEL", "gemini-flash-latest"),
        embedding_provider=env("OPSPILOT_EMBEDDING_PROVIDER", "hashing").lower(),
        embedding_model=env("OPSPILOT_EMBEDDING_MODEL", "gemini-embedding-001"),
        embedding_dim=int(env("OPSPILOT_EMBEDDING_DIM", "384")),
        gemini_api_key=env("GEMINI_API_KEY") or env("GOOGLE_API_KEY") or None,
        qdrant_url=env("QDRANT_URL") or None,
        rrf_k=int(env("OPSPILOT_RRF_K", "60")),
        top_k=int(env("OPSPILOT_TOP_K", "4")),
        damage_window_days=int(env("OPSPILOT_DAMAGE_WINDOW_DAYS", "7")),
        high_value_threshold=float(env("OPSPILOT_HIGH_VALUE_THRESHOLD", "2000")),
    )
