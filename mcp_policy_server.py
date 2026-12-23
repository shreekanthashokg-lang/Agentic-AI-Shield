"""MCP server: hybrid policy retrieval (Qdrant vectors + BM25 + Reciprocal Rank Fusion).

Run standalone (stdio):  python mcp_policy_server.py
"""
from __future__ import annotations

import traceback
from typing import Any

from fastmcp import FastMCP

from rag.hybrid_search import HybridSearcher
from rag.indexing import PolicyIndex, load_policies
from config.settings import get_settings

mcp = FastMCP("opspilot-policy")
_searcher: HybridSearcher | None = None


def _get() -> HybridSearcher:
    global _searcher
    if _searcher is None:
        _searcher = HybridSearcher(PolicyIndex())
    return _searcher


@mcp.tool()
def search_policies(query: str, top_k: int = 4, method: str = "hybrid") -> dict:
    """Search company policies. method: hybrid (vector+BM25+RRF) | vector | bm25. Exact POL-xxx codes are pinned first."""
    try:
        if not isinstance(query, str) or not query.strip():
            return {"ok": False, "error": "INVALID_INPUT", "message": "query is required"}
        if not isinstance(top_k, int) or not 1 <= top_k <= 10:
            return {"ok": False, "error": "INVALID_INPUT", "message": "top_k must be 1..10"}
        s = _get()
        results = s.search(query[:500], top_k=top_k, method=method)
        return {"ok": True, "query": query[:500], "embedder": s.index.embedder.name, "results": results}
    except ValueError as exc:
        return {"ok": False, "error": "INVALID_INPUT", "message": str(exc)}
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        return {"ok": False, "error": "INTERNAL_ERROR", "message": f"{type(exc).__name__}: {exc}"}


@mcp.tool()
def get_policy(code: str) -> dict:
    """Return the full text of one policy by code (e.g. POL-409)."""
    for doc in load_policies(get_settings().policies_dir):
        if doc["code"].upper() == str(code).strip().upper():
            return {"ok": True, "policy": doc}
    return {"ok": False, "error": "POLICY_NOT_FOUND", "message": f"No policy {code}"}


@mcp.tool()
def list_policies() -> dict:
    """List available policy codes and titles."""
    return {"ok": True, "policies": [{"code": d["code"], "title": d["title"], "source": d["source"]}
                                     for d in load_policies(get_settings().policies_dir)]}


@mcp.tool()
def reindex_policies() -> dict:
    """Rebuild vector and BM25 indexes after editing policies/*.md."""
    global _searcher
    _searcher = HybridSearcher(PolicyIndex())
    return {"ok": True, "chunks": len(_searcher.index.chunks), "embedder": _searcher.index.embedder.name}


if __name__ == "__main__":
    mcp.run(show_banner=False)
