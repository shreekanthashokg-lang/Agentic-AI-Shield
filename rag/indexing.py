"""Load policy documents, chunk them, and build Qdrant (vector) and BM25 (lexical) indexes."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from qdrant_client import QdrantClient, models
from rank_bm25 import BM25Okapi

from config.settings import Settings, get_settings
from rag.embeddings import Embedder, get_embedder, tokenize

COLLECTION = "opspilot_policies"


@dataclass(frozen=True)
class Chunk:
    chunk_id: int
    code: str
    title: str
    text: str
    source: str


def load_policies(policies_dir: Path) -> list[dict[str, str]]:
    docs = []
    for path in sorted(Path(policies_dir).glob("*.md")):
        raw = path.read_text(encoding="utf-8")
        meta = {}
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.DOTALL)
        body = raw
        if m:
            for line in m.group(1).splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip()
            body = m.group(2)
        code = meta.get("code") or path.stem
        docs.append({"code": code, "title": meta.get("title", code), "text": body.strip(), "source": path.name})
    return docs


def chunk_document(doc: dict[str, str], max_chars: int = 700) -> list[tuple[str, str]]:
    """Paragraph-aware chunking. Each chunk is prefixed with its policy code/title for lexical recall."""
    paras = [p.strip() for p in re.split(r"\n\s*\n", doc["text"]) if p.strip()]
    chunks, buf = [], ""
    for p in paras:
        if buf and len(buf) + len(p) > max_chars:
            chunks.append(buf)
            buf = p
        else:
            buf = f"{buf}\n\n{p}" if buf else p
    if buf:
        chunks.append(buf)
    return [(doc["code"], f"{doc['code']} {doc['title']}\n{c}") for c in chunks]


class PolicyIndex:
    def __init__(self, settings: Settings | None = None, embedder: Embedder | None = None) -> None:
        self.settings = settings or get_settings()
        self.embedder = embedder or get_embedder(self.settings)
        self.chunks: list[Chunk] = []
        self.bm25: BM25Okapi | None = None
        self.client: QdrantClient | None = None
        self.build()

    def build(self) -> None:
        docs = load_policies(self.settings.policies_dir)
        self.chunks = []
        for doc in docs:
            for code, text in chunk_document(doc):
                self.chunks.append(Chunk(len(self.chunks), code, doc["title"], text, doc["source"]))
        if not self.chunks:
            raise RuntimeError(f"No policy documents found in {self.settings.policies_dir}")
        self.bm25 = BM25Okapi([tokenize(c.text) for c in self.chunks])
        self.client = QdrantClient(url=self.settings.qdrant_url) if self.settings.qdrant_url else QdrantClient(":memory:")
        if self.client.collection_exists(COLLECTION):
            self.client.delete_collection(COLLECTION)
        vectors = self.embedder.embed([c.text for c in self.chunks])
        self.client.create_collection(COLLECTION, vectors_config=models.VectorParams(size=len(vectors[0]), distance=models.Distance.COSINE))
        self.client.upsert(COLLECTION, points=[
            models.PointStruct(id=c.chunk_id, vector=v, payload={"code": c.code, "title": c.title, "source": c.source})
            for c, v in zip(self.chunks, vectors)])
