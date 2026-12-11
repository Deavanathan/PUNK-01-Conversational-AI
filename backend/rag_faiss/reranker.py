"""
Cross-Encoder Re-Ranker for RAG
Re-ranks retrieved chunks using a cross-encoder model for better precision
"""

import numpy as np
from sentence_transformers import CrossEncoder


class ReRanker:
    """Re-rank retrieved chunks using cross-encoder"""
    
    def __init__(self, model_name: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"):
        """
        Initialize re-ranker with cross-encoder model
        
        Args:
            model_name: HuggingFace model name for cross-encoder
        """
        print(f"[RERANKER] Loading cross-encoder: {model_name}")
        self.model = CrossEncoder(model_name, max_length=512)
        print(f"[RERANKER] ✓ Model loaded")
    
    def rerank(self, query: str, chunks: list[str], top_k: int = 3) -> list[tuple[str, float]]:
        """
        Re-rank chunks by relevance to query
        
        Args:
            query: User query
            chunks: List of text chunks
            top_k: Number of top chunks to return
            
        Returns:
            List of (chunk, score) tuples sorted by relevance
        """
        if not chunks:
            return []
        
        # Create query-chunk pairs
        pairs = [[query, chunk] for chunk in chunks]
        
        # Score all pairs
        scores = self.model.predict(pairs)
        
        # Sort by score descending
        ranked_indices = np.argsort(scores)[::-1]
        
        # Return top K chunks with scores
        results = [
            (chunks[idx], float(scores[idx]))
            for idx in ranked_indices[:top_k]
        ]
        
        return results


# Global singleton
_reranker = None


def get_reranker() -> ReRanker:
    """Get or create global re-ranker instance"""
    global _reranker
    if _reranker is None:
        _reranker = ReRanker()
    return _reranker


def rerank_chunks(query: str, chunks: list[str], top_k: int = 3) -> list[str]:
    """
    Convenience function to re-rank chunks
    
    Args:
        query: User query
        chunks: List of text chunks
        top_k: Number of top chunks to return
        
    Returns:
        List of re-ranked chunks (top K)
    """
    reranker = get_reranker()
    ranked = reranker.rerank(query, chunks, top_k)
    return [chunk for chunk, score in ranked]
