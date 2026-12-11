"""
retriever.py – Load FAISS index once, then answer queries with
sub-50 ms retrieval by looking up pickle chunks via the index map.

Usage (standalone test):
    python -m rag_faiss.retriever
"""

import os
import pickle
import numpy as np
import faiss
import google.generativeai as genai

from rag_faiss.config import (
    GEMINI_API_KEY,
    FAISS_INDEX_PATH,
    INDEX_MAP_PATH,
    PICKLES_DIR,
    TOP_K,
    HNSW_EF_SEARCH,
    EMBEDDING_MODEL,
)

# ── Gemini setup ─────────────────────────────────────────────────────
genai.configure(api_key=GEMINI_API_KEY)

# ── Module-level singletons (loaded once) ────────────────────────────
_faiss_index: faiss.Index | None = None
_index_map: dict[int, tuple[str, int]] | None = None
_pickle_cache: dict[str, list[str]] = {}
_query_embedding_cache: dict[str, np.ndarray] = {}  # Query embedding cache


def _ensure_loaded():
    """Load FAISS index and index map into memory on first call."""
    global _faiss_index, _index_map

    if _faiss_index is not None:
        return

    if not os.path.exists(FAISS_INDEX_PATH):
        raise FileNotFoundError(
            f"FAISS index not found at {FAISS_INDEX_PATH}. Run build_index first."
        )

    _faiss_index = faiss.read_index(FAISS_INDEX_PATH)
    _faiss_index.hnsw.efSearch = HNSW_EF_SEARCH

    with open(INDEX_MAP_PATH, "rb") as f:
        _index_map = pickle.load(f)


def _load_pickle(pickle_filename: str) -> list[str]:
    """Load a pickle file, caching it for repeat access."""
    if pickle_filename not in _pickle_cache:
        path = os.path.join(PICKLES_DIR, pickle_filename)
        with open(path, "rb") as f:
            _pickle_cache[pickle_filename] = pickle.load(f)
    return _pickle_cache[pickle_filename]


def _embed_query(text: str) -> np.ndarray:
    """Embed a single query string and normalise for cosine similarity. With caching."""
    
    # Check cache first
    cache_key = text.strip().lower()
    if cache_key in _query_embedding_cache:
        return _query_embedding_cache[cache_key]
    
    # Embed if not cached
    result = genai.embed_content(
        model=EMBEDDING_MODEL,
        content=text,
    )
    vec = np.array([result["embedding"]], dtype=np.float32)
    faiss.normalize_L2(vec)
    
    # Cache the result
    _query_embedding_cache[cache_key] = vec
    
    return vec


def retrieve(query: str, top_k: int = TOP_K, use_reranking: bool = False) -> dict:
    """
    Retrieve the most relevant chunks for a query.

    Args:
        query: User query
        top_k: Number of candidates to retrieve from FAISS
        use_reranking: Whether to apply cross-encoder re-ranking

    Returns:
        {
            "context": "...concatenated chunk text...",
            "sources": ["Achievements.txt", ...]
        }
    """
    _ensure_loaded()

    query_vec = _embed_query(query)
    distances, ids = _faiss_index.search(query_vec, top_k)

    chunks: list[str] = []
    sources_seen: list[str] = []

    for faiss_id in ids[0]:
        if faiss_id == -1:
            continue

        pickle_filename, chunk_idx = _index_map[int(faiss_id)]
        pickle_chunks = _load_pickle(pickle_filename)
        chunks.append(pickle_chunks[chunk_idx])

        source_txt = pickle_filename.replace(".pkl", ".txt")
        if source_txt not in sources_seen:
            sources_seen.append(source_txt)

    # Apply re-ranking if enabled
    if use_reranking and len(chunks) > 3:
        try:
            from rag_faiss.reranker import rerank_chunks
            reranked = rerank_chunks(query, chunks, top_k=3)
            final_chunks = reranked
        except Exception as e:
            # Fallback to top 3 if re-ranking fails
            print(f"[RETRIEVER] Re-ranking failed: {e}, using top 3")
            final_chunks = chunks[:3]
    else:
        final_chunks = chunks[:3]

    return {
        "context": "\n\n".join(final_chunks),
        "sources": sources_seen,
    }


# ── Quick CLI test ───────────────────────────────────────────────────
if __name__ == "__main__":
    import time

    _ensure_loaded()
    print(f"[RETRIEVER] FAISS index loaded: {_faiss_index.ntotal} vectors")

    test_queries = [
        "What awards did students win?",
        "CSE Department BC cutoff mark?",
    ]

    for q in test_queries:
        start = time.perf_counter()
        result = retrieve(q)
        elapsed_ms = (time.perf_counter() - start) * 1000
        print(f"\nQuery: {q}")
        print(f"Sources: {result['sources']}")
        print(f"Latency: {elapsed_ms:.1f} ms")
        print(f"Context (first 300 chars): {result['context'][:300]}")
