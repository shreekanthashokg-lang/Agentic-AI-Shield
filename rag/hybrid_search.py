"""Hybrid retrieval: Qdrant vector search + BM25 keyword search fused with Reciprocal Rank Fusion."""
from __future__ import annotations

import re
from typing import Any

from rag.embeddings import tokenize
from rag.indexing import COLLECTION, PolicyIndex

CODE_RE = re.compile(r"\bPOL-\d{3}\b", re.IGNORECASE)


def rrf(rankings: dict[str, list[int]], k: int = 60) -> dict[int, float]:
    """score(d) = sum over rankers of 1 / (k + rank(d)), rank starting at 1."""
    scores: dict[int, float] = {}
    for ranked in rankings.values():
        for rank, cid in enumerate(ranked, start=1):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return scores


class HybridSearcher:
    def __init__(self, index: PolicyIndex) -> None:
        self.index = index

    def vector_rank(self, query: str, limit: int) -> list[tuple[int, float]]:
        vec = self.index.embedder.embed([query], query=True)[0]
        res = self.index.client.query_points(COLLECTION, query=vec, limit=limit)
        return [(int(p.id), float(p.score)) for p in res.points]

    def bm25_rank(self, query: str, limit: int) -> list[tuple[int, float]]:
        scores = self.index.bm25.get_scores(tokenize(query))
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
        return [(i, float(scores[i])) for i in order[:limit] if scores[i] > 0]

    def search(self, query: str, top_k: int = 4, method: str = "hybrid") -> list[dict[str, Any]]:
        if method not in {"hybrid", "vector", "bm25"}:
            raise ValueError("method must be hybrid, vector or bm25")
        n = len(self.index.chunks)
        pool = min(n, max(top_k * 3, 8))
        vec = self.vector_rank(query, pool) if method in {"hybrid", "vector"} else []
        lex = self.bm25_rank(query, pool) if method in {"hybrid", "bm25"} else []
        vr = {cid: r for r, (cid, _) in enumerate(vec, 1)}
        lr = {cid: r for r, (cid, _) in enumerate(lex, 1)}
        vs, ls = dict(vec), dict(lex)
        fused = rrf({"vector": [c for c, _ in vec], "bm25": [c for c, _ in lex]}, self.index.settings.rrf_k)

        # An explicit policy code in the query is an exact-match lookup: pin those chunks first.
        pinned = {c.chunk_id for c in self.index.chunks if c.code in {m.upper() for m in CODE_RE.findall(query)}}
        ordered = sorted(fused, key=lambda cid: (cid not in pinned, -fused[cid]))
        for cid in pinned:
            if cid not in fused:
                ordered.insert(0, cid)
                fused[cid] = 0.0

        results, seen = [], set()
        for cid in ordered:
            chunk = self.index.chunks[cid]
            if chunk.code in seen:      # one result per policy; the best chunk wins
                continue
            seen.add(chunk.code)
            used = [m for m, ranks in (("vector", vr), ("bm25", lr)) if cid in ranks]
            if cid in pinned:
                used.append("exact_code")
            results.append({
                "code": chunk.code, "title": chunk.title, "text": chunk.text.split("\n", 1)[1] if "\n" in chunk.text else chunk.text,
                "source": chunk.source, "rrf_score": round(fused[cid], 5), "method": method,
                "matched_by": used, "vector_rank": vr.get(cid), "bm25_rank": lr.get(cid),
                "vector_score": round(vs[cid], 4) if cid in vs else None,
                "bm25_score": round(ls[cid], 4) if cid in ls else None,
            })
            if len(results) >= top_k:
                break
        return results
