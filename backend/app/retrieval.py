"""Hybrid retrieval: BM25 keyword scoring plus a vector similarity score, merged with Reciprocal Rank Fusion.

The default embedder is a local hashed bag-of-words-and-trigrams model, so retrieval works with no API key and no
model download. The Embedder interface lets a production deployment swap in a hosted or local neural model.
"""

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
import threading
from functools import lru_cache
from typing import Protocol

from sqlalchemy import text

TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.'-][a-z0-9]+)*")
STOPWORDS = frozenset(
    "a an and are as at be by for from has have in is it its of on or that the this to was were will with "
    "what which who whom how when where why does do did can could should would shall may might must".split()
)


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(text.lower()) if t not in STOPWORDS and len(t) > 1]


class Embedder(Protocol):
    dimensions: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashedEmbedder:
    """Deterministic feature-hashing embedder over word unigrams, bigrams and character trigrams."""

    def __init__(self, dimensions: int = 512) -> None:
        self.dimensions = dimensions

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    def _features(self, text: str) -> list[tuple[str, float]]:
        words = tokenize(text)
        feats: list[tuple[str, float]] = [(f"w:{w}", 1.0) for w in words]
        feats += [(f"b:{a}_{b}", 0.7) for a, b in zip(words, words[1:])]
        for w in words:
            padded = f"#{w}#"
            feats += [(f"c:{padded[i : i + 3]}", 0.25) for i in range(len(padded) - 2)]
        return feats

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for feature, weight in self._features(text):
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[bucket] += sign * weight
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [round(v / norm, 6) for v in vector]


class FastEmbedEmbedder:
    """Neural embeddings (BAAI/bge-small-en-v1.5 by default) via ONNX Runtime. Optional dependency:
    pip install -r requirements-fastembed.txt. The model (~130 MB) downloads on first use to FASTEMBED_CACHE_PATH."""

    def __init__(self, model_name: str = "BAAI/bge-small-en-v1.5") -> None:
        from fastembed import TextEmbedding  # imported lazily so the default install stays light

        self._model = TextEmbedding(model_name=model_name)
        self.dimensions = len(next(iter(self._model.embed(["dimension probe"]))))

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[round(float(x), 6) for x in v] for v in self._model.embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return [round(float(x), 6) for x in next(iter(self._model.query_embed([text])))]


_embedder_lock = threading.Lock()


def get_embedder(name: str = "hashed", model_name: str = "BAAI/bge-small-en-v1.5") -> Embedder:
    """One shared instance per (name, model); the lock stops concurrent first calls loading the model twice."""
    with _embedder_lock:
        return _build_embedder(name, model_name)


@lru_cache
def _build_embedder(name: str, model_name: str) -> Embedder:
    if name == "fastembed":
        return FastEmbedEmbedder(model_name)
    if name != "hashed":
        raise ValueError(f"Unknown embedder {name!r}; use 'hashed' or 'fastembed'.")
    return HashedEmbedder()


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


@dataclass
class IndexedChunk:
    id: str
    document_id: str
    filename: str
    idx: int
    page: int | None
    text: str
    embedding: list[float]


@dataclass
class Hit:
    chunk: IndexedChunk
    score: float
    bm25_rank: int | None
    vector_rank: int | None


def bm25_scores(query_terms: list[str], docs: list[list[str]], k1: float = 1.5, b: float = 0.75) -> list[float]:
    n = len(docs)
    if n == 0:
        return []
    avgdl = sum(len(d) for d in docs) / n or 1.0
    df: Counter[str] = Counter()
    for d in docs:
        df.update(set(d))
    scores = []
    for d in docs:
        tf = Counter(d)
        dl = len(d) or 1
        s = 0.0
        for term in query_terms:
            if term not in tf:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            s += idf * tf[term] * (k1 + 1) / (tf[term] + k1 * (1 - b + b * dl / avgdl))
        scores.append(s)
    return scores


def hybrid_search(query: str, chunks: list[IndexedChunk], embedder: Embedder, k: int = 6, rrf_k: int = 60) -> list[Hit]:
    if not chunks or not query.strip():
        return []
    query_terms = tokenize(query)
    bm25 = bm25_scores(query_terms, [tokenize(c.text) for c in chunks])
    qvec = query_vector(embedder, query)
    # Chunks indexed with a different embedder (after switching DOCFLOW_EMBEDDER) fall back to keyword-only ranking
    # until the document is reprocessed. Only the vector size is compared: after switching between two models of the
    # same size, reprocess documents.
    vec = [cosine(qvec, c.embedding) if len(c.embedding) == len(qvec) else 0.0 for c in chunks]

    bm25_order = [i for i in sorted(range(len(chunks)), key=lambda i: -bm25[i]) if bm25[i] > 0]
    vec_order = [i for i in sorted(range(len(chunks)), key=lambda i: -vec[i]) if vec[i] > 0.05]
    bm25_rank = {i: r for r, i in enumerate(bm25_order)}
    vec_rank = {i: r for r, i in enumerate(vec_order)}

    fused: dict[int, float] = {}
    for i, r in bm25_rank.items():
        fused[i] = fused.get(i, 0.0) + 1.0 / (rrf_k + r + 1)
    for i, r in vec_rank.items():
        fused[i] = fused.get(i, 0.0) + 1.0 / (rrf_k + r + 1)

    ranked = sorted(fused, key=lambda i: -fused[i])[:k]
    top = fused[ranked[0]] if ranked else 1.0
    return [
        Hit(chunk=chunks[i], score=round(fused[i] / top, 3), bm25_rank=bm25_rank.get(i), vector_rank=vec_rank.get(i))
        for i in ranked
    ]


def best_snippet(text: str, query: str, width: int = 420) -> str:
    """Return the part of a chunk that best matches the query, so citations show the relevant passage."""
    if len(text) <= width:
        return text
    q_terms = set(tokenize(query))
    best_pos, best_score = 0, -1
    for match in re.finditer(r"[^.!?\n]+[.!?]?", text):
        score = len(q_terms & set(tokenize(match.group(0))))
        if score > best_score:
            best_pos, best_score = match.start(), score
    start = max(0, min(best_pos - width // 4, len(text) - width))
    snippet = text[start : start + width].strip()
    return ("... " if start > 0 else "") + snippet + (" ..." if start + width < len(text) else "")


def best_sentence(text: str, query: str, max_chars: int = 300) -> str:
    """The sentence of a chunk that shares the most terms with the query, so the citation panel can highlight it.
    A line break inside a sentence (a wrapped PDF line: no end punctuation, next line starts in lower case) is joined;
    sentences end at . ! or ? followed by whitespace, so amounts such as 7,506.00 stay whole. Ties go to the longer
    sentence, so a short heading does not win, and no sentence is returned when none shares a term with the query."""
    joined = re.sub(r"(?<![.!?:])[ \t]*\n[ \t]*(?=[a-z])", " ", text)
    q_terms = set(tokenize(query))
    best, best_key = "", (0, 0)
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", joined):
        sentence = sentence.strip()
        tokens = tokenize(sentence)
        key = (len(q_terms & set(tokens)), len(tokens))
        if key[0] > 0 and key > best_key:
            best, best_key = sentence, key
    return best[:max_chars].strip()


# ---- Postgres: search inside the database ----------------------------------------------------------------------
# On Postgres the API does not load every chunk a user owns for each question. Full-text search (and pgvector, when
# the extension is available) pick a few dozen candidate chunks in the database; hybrid_search then ranks only those.


def store_vectors(conn, rows: list[dict]) -> None:
    """Copy chunk embeddings into the pgvector column."""
    conn.execute(
        text("UPDATE chunks SET embedding_vec = CAST(:vec AS vector) WHERE id = :id"),
        [{"id": r["id"], "vec": "[" + ",".join(str(x) for x in r["embedding"]) + "]"} for r in rows],
    )


def candidate_ids(
    conn, owner: str, query: str, query_vector: list[float], document_ids: list[str], vectors: bool, limit: int = 40
) -> list[str]:
    """Chunk ids that match the question by keywords or by vector distance, best first, at most 2 * limit."""
    terms = sorted({re.sub(r"[^a-z0-9]", "", t) for t in tokenize(query)} - {""})
    scope = "owner = :owner" + (" AND document_id = ANY(:docs)" if document_ids else "")
    params: dict = {"owner": owner, "docs": document_ids, "limit": limit}
    ids: list[str] = []
    if terms:
        params["tsq"] = " | ".join(terms)
        ids += conn.execute(
            text(
                f"SELECT id FROM chunks WHERE {scope} AND to_tsvector('english', text) @@ to_tsquery('english', :tsq) "
                "ORDER BY ts_rank_cd(to_tsvector('english', text), to_tsquery('english', :tsq)) DESC LIMIT :limit"
            ),
            params,
        ).scalars().all()
    if vectors:
        params["qv"] = "[" + ",".join(str(x) for x in query_vector) + "]"
        params["dims"] = len(query_vector)
        ids += conn.execute(
            text(
                f"SELECT id FROM chunks WHERE {scope} AND embedding_vec IS NOT NULL "
                "AND vector_dims(embedding_vec) = :dims ORDER BY embedding_vec <=> CAST(:qv AS vector) LIMIT :limit"
            ),
            params,
        ).scalars().all()
    return list(dict.fromkeys(ids))


def query_vector(embedder: Embedder, query: str) -> list[float]:
    embed_query = getattr(embedder, "embed_query", None)
    return embed_query(query) if embed_query else embedder.embed([query])[0]
