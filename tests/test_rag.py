import pytest

from config.settings import get_settings
from core.decision_engine import parse_threshold, parse_window_days
from rag.embeddings import GeminiEmbedder, HashingEmbedder, get_embedder
from rag.hybrid_search import HybridSearcher, rrf
from rag.indexing import PolicyIndex, chunk_document, load_policies


@pytest.fixture(scope="module")
def searcher():
    return HybridSearcher(PolicyIndex())


def test_policies_loaded_with_metadata():
    docs = {d["code"]: d for d in load_policies(get_settings().policies_dir)}
    assert set(docs) == {"POL-101", "POL-204", "POL-409", "POL-512"}
    assert docs["POL-409"]["title"] == "Fraud Flagged Accounts Protocol"


@pytest.mark.parametrize("code", ["POL-101", "POL-204", "POL-409", "POL-512"])
def test_exact_code_retrieval_ranks_first(searcher, code):
    top = searcher.search(f"what does {code} say?", top_k=3)[0]
    assert top["code"] == code and "exact_code" in top["matched_by"]


@pytest.mark.parametrize("query,expected", [
    ("fraud flagged account must not get automated refund", "POL-409"),
    ("suspicious chargeback account escalate security", "POL-409"),
    ("opened electronics buyer remorse restocking fee", "POL-512"),
    ("refund above 2000 rupees supervisor approval", "POL-204"),
    ("damaged item refund window days after delivery", "POL-101"),
    ("my package arrived cracked", "POL-101"),
])
def test_semantic_and_keyword_queries(searcher, query, expected):
    assert searcher.search(query, top_k=2)[0]["code"] == expected


def test_each_retrieval_method_works_and_reports_provenance(searcher):
    q = "fraud flagged account escalate"
    v, b, h = (searcher.search(q, 3, m) for m in ("vector", "bm25", "hybrid"))
    assert v and b and h
    assert all(r["vector_rank"] is not None for r in v) and all(r["bm25_rank"] is not None for r in b)
    assert {"vector", "bm25"} <= set(h[0]["matched_by"])
    assert all(r["source"].endswith(".md") and r["text"] for r in h)
    with pytest.raises(ValueError):
        searcher.search(q, 3, "magic")


def test_rrf_math():
    scores = rrf({"a": [1, 2, 3], "b": [3, 1]}, k=60)
    assert scores[1] == pytest.approx(1 / 61 + 1 / 62)
    assert scores[3] == pytest.approx(1 / 63 + 1 / 61)
    assert scores[2] == pytest.approx(1 / 62)
    assert max(scores, key=scores.get) == 1


def test_chunking_keeps_code_prefix_and_splits_long_docs():
    doc = {"code": "POL-X", "title": "T", "text": "\n\n".join(["para " * 60] * 4), "source": "x.md"}
    chunks = chunk_document(doc, max_chars=400)
    assert len(chunks) > 1 and all(c[1].startswith("POL-X T") for c in chunks)


def test_embedder_deterministic_normalised_and_fallback(monkeypatch):
    e = HashingEmbedder(64)
    a, b = e.embed(["damaged item"])[0], e.embed(["damaged item"])[0]
    assert a == b and sum(x * x for x in a) == pytest.approx(1.0)
    assert e.embed(["broken"])[0] == e.embed(["damaged"])[0]          # thesaurus normalisation
    monkeypatch.setenv("OPSPILOT_EMBEDDING_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False); monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    assert get_embedder().name == "hashing"                            # graceful fallback without credentials


def test_gemini_failure_falls_back_to_hashing(monkeypatch):
    monkeypatch.setenv("OPSPILOT_EMBEDDING_PROVIDER", "gemini"); monkeypatch.setenv("GEMINI_API_KEY", "invalid-test-key")
    def boom(self, texts, query=False):
        raise RuntimeError("simulated provider outage")
    monkeypatch.setattr(GeminiEmbedder, "embed", boom)
    assert get_embedder().name == "hashing"


def test_policy_documents_match_enforced_settings():
    s = get_settings()
    docs = {d["code"]: d["text"] for d in load_policies(s.policies_dir)}
    assert parse_window_days(docs["POL-101"]) == s.damage_window_days
    assert parse_threshold(docs["POL-204"]) == s.high_value_threshold
