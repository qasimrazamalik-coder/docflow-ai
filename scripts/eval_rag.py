"""Retrieval evaluation over the sample documents: hit@3 and MRR for the hybrid search.

Each case is a question and a phrase that must appear in the retrieved chunk that answers it. All three samples are
indexed together, so retrieval also has to pick the right document.

Usage (from the repository root):
    python scripts/eval_rag.py                          # app defaults
    python scripts/eval_rag.py --chunk-size 300 --overlap 50   # smaller chunks: a harder test
    python scripts/eval_rag.py --embedder fastembed     # needs: pip install -r backend/requirements-fastembed.txt
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.ingestion import chunk_pages, detect_type, extract_text  # noqa: E402
from app.retrieval import IndexedChunk, get_embedder, hybrid_search  # noqa: E402

CASES: list[tuple[str, str]] = [
    ("What is the total amount due on the invoice?", "Total amount due: $7,506.00"),
    ("When is the invoice payment due?", "Payment due: 31 December 2026"),
    ("What is the late fee for overdue invoices?", "late fee of 1.5% per month"),
    ("How much tax was charged?", "Tax (8%): $556.00"),
    ("When does the dashboard licence renew and at what price?", "renews on 15 January 2027"),
    ("What happens if the licence is not renewed?", "pause data refreshes"),
    ("Who are the parties to the services agreement?", "between Bluepeak Retail Ltd"),
    ("How much is the monthly retainer?", "monthly retainer of $1,200.00"),
    ("How long does the agreement last and how does it renew?", "runs for twelve months"),
    ("Can either party terminate for breach?", "terminate for material breach"),
    ("What is the provider's liability cap?", "liability is limited to the fees paid"),
    ("How quickly must a data breach be reported?", "within 72 hours"),
    ("How did paid social revenue change in Q4?", "Paid social revenue grew 18%"),
    ("What Q1 2027 paid media budget was proposed?", "budget of $45,000"),
    ("Who will automate the weekly performance report?", "Daniel will automate the weekly performance report"),
    ("What risks were raised for Google Shopping?", "product feed update"),
]


def build_index(embedder_name: str, chunk_size: int, overlap: int) -> tuple[list[IndexedChunk], object]:
    embedder = get_embedder(embedder_name)
    indexed: list[IndexedChunk] = []
    for path in sorted((ROOT / "samples").iterdir()):
        data = path.read_bytes()
        pieces = chunk_pages(extract_text(detect_type(path.name, data), data).pages, chunk_size, overlap)
        vectors = embedder.embed([p.text for p in pieces])
        indexed += [
            IndexedChunk(f"{path.name}:{p.idx}", path.name, path.name, p.idx, p.page, p.text, v)
            for p, v in zip(pieces, vectors)
        ]
    return indexed, embedder


def evaluate(embedder_name: str = "hashed", chunk_size: int = 1000, overlap: int = 150, k: int = 6) -> dict:
    chunks, embedder = build_index(embedder_name, chunk_size, overlap)
    hits_at_3, reciprocal_ranks, misses = 0, [], []
    for question, expected in CASES:
        results = hybrid_search(question, chunks, embedder, k=k)
        rank = next((i + 1 for i, h in enumerate(results) if expected in h.chunk.text), None)
        hits_at_3 += 1 if rank and rank <= 3 else 0
        reciprocal_ranks.append(1 / rank if rank else 0.0)
        if not rank or rank > 1:
            misses.append((question, rank))
    return {
        "chunks": len(chunks),
        "cases": len(CASES),
        "hit@3": hits_at_3 / len(CASES),
        "mrr": sum(reciprocal_ranks) / len(CASES),
        "not_first": misses,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--embedder", default="hashed", choices=["hashed", "fastembed"])
    parser.add_argument("--chunk-size", type=int, default=1000)
    parser.add_argument("--overlap", type=int, default=150)
    args = parser.parse_args()
    result = evaluate(args.embedder, args.chunk_size, args.overlap)
    print(
        f"embedder={args.embedder} chunk_size={args.chunk_size} chunks={result['chunks']} cases={result['cases']}\n"
        f"hit@3 = {result['hit@3']:.2f}   MRR = {result['mrr']:.3f}"
    )
    for question, rank in result["not_first"]:
        print(f"  rank {rank or 'miss'}: {question}")


if __name__ == "__main__":
    main()
