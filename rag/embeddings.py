"""Embedding providers. 'hashing' is a fully offline fallback; 'gemini' uses the Gemini embeddings API."""
from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Protocol

from config.settings import Settings, get_settings

log = logging.getLogger("opspilot.embeddings")

# Tiny domain thesaurus so the offline embedder behaves a little like a semantic model for this domain.
SYNONYMS = {
    "broken": "damaged", "broke": "damaged", "cracked": "damaged", "shattered": "damaged", "defective": "damaged",
    "faulty": "damaged", "smashed": "damaged", "damage": "damaged", "torn": "damaged",
    "money": "refund", "reimbursement": "refund", "reimburse": "refund", "refunds": "refund",
    "fraudulent": "fraud", "suspicious": "fraud", "scam": "fraud", "flagged": "fraud", "chargeback": "fraud",
    "expensive": "high-value", "costly": "high-value", "pricey": "high-value",
    "manager": "supervisor", "approve": "approval", "authorise": "approval", "authorize": "approval",
    "gadget": "electronics", "headphones": "electronics", "smartwatch": "electronics", "laptop": "electronics",
    "phone": "electronics", "opened": "opened", "unboxed": "opened", "remorse": "remorse", "mind": "remorse",
    "return": "refund", "days": "window", "deadline": "window", "period": "window",
}
_TOKEN = re.compile(r"[a-z0-9₹\-]+")


def tokenize(text: str) -> list[str]:
    return [SYNONYMS.get(t, t) for t in _TOKEN.findall(text.lower())]


class Embedder(Protocol):
    name: str
    dim: int
    def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]: ...


class HashingEmbedder:
    """Feature-hashing bag of (synonym-normalised) unigrams + bigrams. Deterministic, offline, no downloads."""
    name = "hashing"

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def _bucket(self, feature: str) -> tuple[int, float]:
        h = hashlib.blake2b(feature.encode(), digest_size=8).digest()
        n = int.from_bytes(h, "big")
        return n % self.dim, 1.0 if (n >> 63) & 1 else -1.0

    def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            toks = tokenize(text)
            feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
            for f in feats:
                idx, sign = self._bucket(f)
                vec[idx] += sign
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


class GeminiEmbedder:
    def __init__(self, api_key: str, model: str, dim: int) -> None:
        from google import genai  # lazy: optional dependency
        self._client = genai.Client(api_key=api_key)
        self.model, self.dim, self.name = model, dim, f"gemini:{model}"

    def embed(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        from google.genai import types
        cfg = types.EmbedContentConfig(task_type="RETRIEVAL_QUERY" if query else "RETRIEVAL_DOCUMENT",
                                       output_dimensionality=self.dim)
        resp = self._client.models.embed_content(model=self.model, contents=texts, config=cfg)
        vecs = [list(e.values) for e in resp.embeddings]
        out = []
        for v in vecs:  # reduced-dimension Gemini vectors must be re-normalised
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / norm for x in v])
        return out


def get_embedder(settings: Settings | None = None) -> Embedder:
    s = settings or get_settings()
    if s.embedding_provider == "gemini":
        if not s.gemini_api_key:
            log.warning("GEMINI_API_KEY missing; falling back to offline hashing embedder")
        else:
            try:
                emb = GeminiEmbedder(s.gemini_api_key, s.embedding_model, s.embedding_dim)
                emb.embed(["connectivity check"])  # fail fast, then fall back below
                return emb
            except Exception as exc:  # network, quota, bad key, SDK problems
                log.warning("Gemini embeddings unavailable (%s); falling back to hashing embedder", exc)
    return HashingEmbedder(s.embedding_dim)
