"""Unit tests for the cost-aware router, using a fake remote provider (no network)."""

import os
import tempfile

os.environ.setdefault("DOCFLOW_DATA_DIR", tempfile.mkdtemp(prefix="docflow-router-"))
os.environ.setdefault("DOCFLOW_JWT_SECRET", "test-secret")

from app.config import Settings  # noqa: E402
from app.llm import AIRouter, ProviderError, truncate_to_tokens  # noqa: E402
from app.retrieval import HashedEmbedder, IndexedChunk, hybrid_search  # noqa: E402
from app.schemas import ExtractedInfo  # noqa: E402


class FakeRemote:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, model, system, user, json_mode, max_tokens):
        self.calls.append(model)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply, 1000, 200


def make_router(replies, **overrides) -> tuple[AIRouter, FakeRemote]:
    settings = Settings(llm_provider="local", **overrides)
    router = AIRouter(settings)
    fake = FakeRemote(replies)
    router.remote = fake  # type: ignore[assignment]
    return router, fake


def test_extract_uses_fast_model_and_validates_json():
    router, fake = make_router(['{"document_type": "invoice", "title": "INV-1"}'])
    info, usage = router.run(task="extract", owner="a@x", prompt="doc", schema=ExtractedInfo, local_fn=lambda: None)
    assert isinstance(info, ExtractedInfo) and info.document_type == "invoice"
    assert usage.tier == "fast" and fake.calls == [router.settings.llm_fast_model]
    assert usage.cost_usd > 0


def test_invalid_json_retries_then_falls_back_to_local():
    router, fake = make_router(["not json", "still not json"])
    info, usage = router.run(
        task="extract", owner="b@x", prompt="doc2", schema=ExtractedInfo, local_fn=lambda: ExtractedInfo(title="local")
    )
    assert info.title == "local" and usage.tier == "local" and len(fake.calls) == 2


def test_provider_error_falls_back():
    router, _ = make_router([ProviderError("down")])
    result, usage = router.run(task="summarize", owner="c@x", prompt="doc3", local_fn=lambda: "fallback summary")
    assert result == "fallback summary" and usage.model.startswith("local")


def test_budget_exhaustion_routes_to_local():
    router, fake = make_router(["unused"], user_daily_token_budget=10)
    result, usage = router.run(task="answer", owner="d@x", prompt="q", local_fn=lambda: "free answer")
    assert result == "free answer" and usage.tier == "local" and fake.calls == []


def test_cache_hit_costs_nothing():
    router, fake = make_router(["first answer"])
    router.run(task="answer", owner="e@x", prompt="same", local_fn=lambda: "x")
    result, usage = router.run(task="answer", owner="e@x", prompt="same", local_fn=lambda: "x")
    assert result == "first answer" and usage.cached and usage.cost_usd == 0 and len(fake.calls) == 1


def test_truncation_keeps_head_and_tail():
    text = "A" * 5000 + "B" * 5000
    out = truncate_to_tokens(text, 500)
    assert out.startswith("A") and out.endswith("B") and "omitted" in out and len(out) < 2200


def test_hybrid_search_ranks_relevant_chunk_first():
    embedder = HashedEmbedder()
    texts = [
        "The invoice total amount due is $7,506.00",
        "Attendees discussed the Q1 media budget",
        "Termination requires 60 days notice",
    ]
    chunks = [
        IndexedChunk(str(i), "d", "f", i, None, t, v) for i, (t, v) in enumerate(zip(texts, embedder.embed(texts)))
    ]
    hits = hybrid_search("how much notice to terminate", chunks, embedder, k=2)
    assert hits[0].chunk.text.startswith("Termination")


def test_retrieval_quality_on_samples():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    import eval_rag

    result = eval_rag.evaluate("hashed", chunk_size=300, overlap=50)
    assert result["hit@3"] >= 0.9 and result["mrr"] >= 0.8, result


def test_mismatched_embeddings_fall_back_to_keywords():
    old = IndexedChunk("a:0", "a", "a.txt", 0, None, "late fee of 1.5% per month", [0.1] * 384)
    other = IndexedChunk("b:0", "b", "b.txt", 0, None, "liability cap", [0.1] * 384)
    hits = hybrid_search("late fee", [old, other], HashedEmbedder(), k=2)
    assert hits and hits[0].chunk.id == "a:0" and hits[0].vector_rank is None
