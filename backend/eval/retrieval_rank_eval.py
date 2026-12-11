"""
retrieval_rank_eval.py
======================
Measures Recall@K and Precision@K for the FAISS HNSW retriever
against the labelled ground-truth sources in test_dataset.json.

How it works
------------
Each sample in the dataset has a "contexts" list of expected source
files, e.g. ["Fees_Structure.txt"].  The retriever returns the top-K
chunks and exposes which source file each chunk came from via the
"sources" key.

  Hit  = at least one expected source appears in the retrieved sources
  Recall@K   = fraction of expected sources that appear in top-K results
  Precision@K = fraction of retrieved sources that are expected

Both are averaged over all 25 samples to give the final score.

Usage
-----
    # From the backend/ directory:
    python eval/retrieval_rank_eval.py

    # Choose a different K:
    python eval/retrieval_rank_eval.py --k 3

    # Save JSON + text report to a custom folder:
    python eval/retrieval_rank_eval.py --k 5 --output eval/reports/rank_eval
"""

import sys
import os
import json
import time
import argparse
from pathlib import Path
from datetime import datetime
from typing import List, Dict

# ── Path bootstrap (run from anywhere inside the repo) ────────────────
EVAL_DIR = Path(__file__).parent          # …/backend/eval
BACKEND_DIR = EVAL_DIR.parent             # …/backend
sys.path.insert(0, str(BACKEND_DIR))

from rag_faiss.retriever import _ensure_loaded, retrieve   # noqa: E402


# ─────────────────────────────────────────────────────────────────────
# Core metric helpers
# ─────────────────────────────────────────────────────────────────────

def recall_at_k(expected: List[str], retrieved: List[str]) -> float:
    """
    Recall@K = |relevant ∩ retrieved| / |relevant|

    What fraction of the expected sources were actually returned?
    Score is 1.0 when every expected file appears in the retrieved list,
    0.0 when none do.

    Args:
        expected   – list of source filenames that SHOULD be retrieved
                     (from test_dataset.json "contexts" field)
        retrieved  – list of source filenames actually returned by
                     retrieve() for this query
    """
    if not expected:
        return 1.0  # nothing to find → trivially satisfied
    hits = sum(1 for src in expected if src in retrieved)
    return hits / len(expected)


def precision_at_k(expected: List[str], retrieved: List[str]) -> float:
    """
    Precision@K = |relevant ∩ retrieved| / |retrieved|

    What fraction of the returned sources are actually relevant?
    Score is 1.0 when every retrieved file is in the expected set,
    0.0 when none are.

    Args:
        expected  – same as above
        retrieved – same as above
    """
    if not retrieved:
        return 0.0  # nothing retrieved → no precision
    hits = sum(1 for src in retrieved if src in expected)
    return hits / len(retrieved)


def hit_rate_at_k(expected: List[str], retrieved: List[str]) -> float:
    """
    Hit Rate@K = 1 if any expected source is in retrieved, else 0.
    Also known as 'binary recall' – the simplest retrieval pass/fail.
    """
    return 1.0 if any(src in retrieved for src in expected) else 0.0


# ─────────────────────────────────────────────────────────────────────
# Evaluator
# ─────────────────────────────────────────────────────────────────────

def run_retrieval_rank_eval(
    dataset_path: str,
    k: int = 5,
    verbose: bool = True,
) -> Dict:
    """
    Run Recall@K and Precision@K over every sample in the dataset.

    Returns a results dict with per-sample detail and aggregate scores.
    """
    # Load test data
    with open(dataset_path, "r", encoding="utf-8") as f:
        dataset = json.load(f)

    # Warm up the FAISS index (loads once into RAM)
    if verbose:
        print(f"\n{'='*70}")
        print(f"  RETRIEVAL RANKING EVALUATION  —  Recall@{k} / Precision@{k}")
        print(f"{'='*70}")
        print(f"  Dataset : {dataset_path}")
        print(f"  Samples : {len(dataset)}")
        print(f"  K       : {k}")
        print(f"{'='*70}\n")
        print("  [*] Loading FAISS index …", end=" ", flush=True)

    _ensure_loaded()

    if verbose:
        print("done.\n")

    sample_results = []
    errors = 0

    for idx, sample in enumerate(dataset, 1):
        question        = sample["question"]
        # Normalise expected sources to lowercase for safe comparison
        expected_raw    = sample.get("contexts", [])
        expected        = [s.strip() for s in expected_raw]

        try:
            t0 = time.perf_counter()
            result = retrieve(question, top_k=k)
            elapsed_ms = (time.perf_counter() - t0) * 1000

            retrieved = result["sources"]  # list of "Foo.txt" strings

            r_at_k  = recall_at_k(expected, retrieved)
            p_at_k  = precision_at_k(expected, retrieved)
            hit     = hit_rate_at_k(expected, retrieved)

            sample_result = {
                "id"           : idx,
                "question"     : question,
                "expected"     : expected,
                "retrieved"    : retrieved,
                "recall_at_k"  : round(r_at_k, 4),
                "precision_at_k": round(p_at_k, 4),
                "hit"          : hit,
                "latency_ms"   : round(elapsed_ms, 1),
            }
            sample_results.append(sample_result)

            # Per-sample console output
            if verbose:
                hit_icon = "✅" if hit else "❌"
                print(f"  [{idx:02d}/{len(dataset)}] {hit_icon} "
                      f"R@{k}={r_at_k:.2f}  P@{k}={p_at_k:.2f}  "
                      f"({elapsed_ms:.0f} ms)")
                print(f"        Q : {question[:70]}")
                print(f"        Expected  : {expected}")
                print(f"        Retrieved : {retrieved}")
                print()

        except Exception as exc:
            errors += 1
            if verbose:
                print(f"  [{idx:02d}] ❌ ERROR: {exc}\n")

    # ── Aggregate scores ─────────────────────────────────────────────
    n = len(sample_results)
    if n == 0:
        raise RuntimeError("No samples evaluated successfully.")

    avg_recall    = sum(r["recall_at_k"]    for r in sample_results) / n
    avg_precision = sum(r["precision_at_k"] for r in sample_results) / n
    avg_hit_rate  = sum(r["hit"]            for r in sample_results) / n
    avg_latency   = sum(r["latency_ms"]     for r in sample_results) / n

    # Per-K breakdown (also evaluate at k=1 and k=3 for free)
    # (uses the already-retrieved lists, capped to k=1 and k=3)
    sub_k_scores = {}
    for sub_k in [1, 3, 5]:
        if sub_k > k:
            continue
        sub_recalls    = []
        sub_precisions = []
        for r in sample_results:
            capped_retrieved = r["retrieved"][:sub_k]
            sub_recalls.append(recall_at_k(r["expected"], capped_retrieved))
            sub_precisions.append(precision_at_k(r["expected"], capped_retrieved))
        sub_k_scores[sub_k] = {
            "recall"   : round(sum(sub_recalls)    / n, 4),
            "precision": round(sum(sub_precisions) / n, 4),
        }

    aggregate = {
        f"recall_at_{k}"   : round(avg_recall, 4),
        f"precision_at_{k}": round(avg_precision, 4),
        f"hit_rate_at_{k}" : round(avg_hit_rate, 4),
        "avg_retrieval_latency_ms": round(avg_latency, 1),
        "samples_evaluated": n,
        "errors"           : errors,
        "k"                : k,
        "sub_k_breakdown"  : sub_k_scores,
    }

    return {
        "aggregate"     : aggregate,
        "per_sample"    : sample_results,
        "timestamp"     : datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "dataset_path"  : dataset_path,
    }


# ─────────────────────────────────────────────────────────────────────
# Report formatter
# ─────────────────────────────────────────────────────────────────────

def format_report(results: Dict, k: int) -> str:
    agg = results["aggregate"]
    samples = results["per_sample"]

    lines = []
    lines.append("=" * 70)
    lines.append("RETRIEVAL RANKING EVALUATION REPORT")
    lines.append("=" * 70)
    lines.append(f"  Timestamp  : {results['timestamp']}")
    lines.append(f"  Dataset    : {results['dataset_path']}")
    lines.append(f"  K          : {k}")
    lines.append(f"  Samples    : {agg['samples_evaluated']}  (errors: {agg['errors']})")
    lines.append("")

    lines.append("AGGREGATE SCORES")
    lines.append("-" * 70)
    lines.append(f"  Recall@{k}              : {agg[f'recall_at_{k}']:.4f}"
                 f"  ({agg[f'recall_at_{k}']*100:.1f}%)")
    lines.append(f"  Precision@{k}           : {agg[f'precision_at_{k}']:.4f}"
                 f"  ({agg[f'precision_at_{k}']*100:.1f}%)")
    lines.append(f"  Hit Rate@{k}            : {agg[f'hit_rate_at_{k}']:.4f}"
                 f"  ({agg[f'hit_rate_at_{k}']*100:.1f}%)")
    lines.append(f"  Avg Retrieval Latency  : {agg['avg_retrieval_latency_ms']:.1f} ms")
    lines.append("")

    if agg.get("sub_k_breakdown"):
        lines.append("SUB-K BREAKDOWN  (using retrieved list capped at sub-K)")
        lines.append("-" * 70)
        lines.append(f"  {'K':>4}  {'Recall':>10}  {'Precision':>12}")
        lines.append(f"  {'-'*4}  {'-'*10}  {'-'*12}")
        for sub_k, scores in sorted(agg["sub_k_breakdown"].items()):
            lines.append(f"  {sub_k:>4}  {scores['recall']:>10.4f}  {scores['precision']:>12.4f}")
        lines.append("")

    lines.append("PER-SAMPLE RESULTS")
    lines.append("-" * 70)
    lines.append(f"  {'#':>3}  {'R@K':>6}  {'P@K':>6}  {'Hit':>4}  {'ms':>6}  Question")
    lines.append(f"  {'-'*3}  {'-'*6}  {'-'*6}  {'-'*4}  {'-'*6}  {'-'*40}")

    for s in samples:
        hit_icon = "✅" if s["hit"] else "❌"
        q = s["question"][:45] + "…" if len(s["question"]) > 45 else s["question"]
        lines.append(
            f"  {s['id']:>3}  {s['recall_at_k']:>6.2f}  {s['precision_at_k']:>6.2f}"
            f"  {hit_icon:>4}  {s['latency_ms']:>6.0f}  {q}"
        )

    lines.append("")
    lines.append("METRIC DEFINITIONS")
    lines.append("-" * 70)
    lines.append("  Recall@K    = (expected sources found in top-K) / (total expected sources)")
    lines.append("               Measures: 'Did we find everything we needed?'")
    lines.append("  Precision@K = (expected sources found in top-K) / (total sources retrieved)")
    lines.append("               Measures: 'Was what we retrieved actually relevant?'")
    lines.append("  Hit Rate@K  = 1 if ANY expected source appears in top-K, else 0")
    lines.append("               Measures: 'Did at least one good result appear?'")
    lines.append("=" * 70)

    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────────
# Save helpers
# ─────────────────────────────────────────────────────────────────────

def save_results(results: Dict, output_dir: str, k: int):
    os.makedirs(output_dir, exist_ok=True)

    # JSON — full detail
    json_path = os.path.join(output_dir, f"retrieval_rank_k{k}.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2)
    print(f"\n  Saved JSON  → {json_path}")

    # Text report
    txt_path = os.path.join(output_dir, f"retrieval_rank_k{k}_report.txt")
    report   = format_report(results, k)
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(report)
    print(f"  Saved report→ {txt_path}")

    return report


# ─────────────────────────────────────────────────────────────────────
# CLI entry point
# ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Measure Recall@K and Precision@K for the FAISS retriever."
    )
    parser.add_argument(
        "--k", type=int, default=5,
        help="Number of top results to evaluate (default: 5)"
    )
    parser.add_argument(
        "--dataset", type=str,
        default=str(EVAL_DIR / "test_dataset.json"),
        help="Path to test_dataset.json"
    )
    parser.add_argument(
        "--output", type=str,
        default=str(EVAL_DIR / "reports" / "rank_eval"),
        help="Directory to save report files"
    )
    parser.add_argument(
        "--quiet", action="store_true",
        help="Suppress per-sample console output"
    )
    args = parser.parse_args()

    results = run_retrieval_rank_eval(
        dataset_path=args.dataset,
        k=args.k,
        verbose=not args.quiet,
    )

    report = save_results(results, args.output, args.k)

    agg = results["aggregate"]
    print(f"\n{'='*70}")
    print(f"  FINAL SCORES  (K={args.k}, n={agg['samples_evaluated']})")
    print(f"{'='*70}")
    print(f"  Recall@{args.k}    : {agg[f'recall_at_{args.k}']:.4f}"
          f"  ({agg[f'recall_at_{args.k}']*100:.1f}%)")
    print(f"  Precision@{args.k} : {agg[f'precision_at_{args.k}']:.4f}"
          f"  ({agg[f'precision_at_{args.k}']*100:.1f}%)")
    print(f"  Hit Rate@{args.k}  : {agg[f'hit_rate_at_{args.k}']:.4f}"
          f"  ({agg[f'hit_rate_at_{args.k}']*100:.1f}%)")
    print(f"  Avg Latency : {agg['avg_retrieval_latency_ms']:.1f} ms")
    print(f"{'='*70}\n")


if __name__ == "__main__":
    main()
