"""
RAG Performance Diagnostic Tool
Comprehensive measurement and analysis of RAG system performance

Measures:
1. Retrieval Quality (MRR, Precision@K, Recall@K, NDCG)
2. Retrieval Speed (latency breakdown)
3. Embedding Quality (cosine similarity distribution)
4. Index Quality (coverage, overlap, diversity)
5. Context Relevance (semantic similarity to query)
6. Failure Analysis (missed queries, low-confidence retrievals)
"""

import json
import sys
import os
import time
import numpy as np
from pathlib import Path
from typing import List, Dict, Tuple
from collections import defaultdict
import google.generativeai as genai

# Add backend to path
backend_path = Path(__file__).parent.parent
sys.path.insert(0, str(backend_path))

from rag_faiss import retriever
from rag_faiss.config import GEMINI_API_KEY, TOP_K, KNOWLEDGE_FILES

genai.configure(api_key=GEMINI_API_KEY)


class RAGDiagnostic:
    """Comprehensive RAG system diagnostics"""
    
    def __init__(self, test_dataset_path: str):
        self.test_dataset_path = test_dataset_path
        self.test_data = self._load_test_data()
        retriever._ensure_loaded()
        self.faiss_index = retriever._faiss_index
        
    def _load_test_data(self) -> List[Dict]:
        """Load test dataset from JSON file"""
        with open(self.test_dataset_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def run_full_diagnostic(self, output_dir: str = None) -> Dict:
        """Run all diagnostic tests"""
        print("=" * 80)
        print("RAG SYSTEM DIAGNOSTIC REPORT")
        print("=" * 80)
        
        results = {}
        
        # 1. Index Statistics
        print("\n[1/7] Analyzing Index Statistics...")
        results['index_stats'] = self.analyze_index_stats()
        
        # 2. Retrieval Speed Breakdown
        print("\n[2/7] Measuring Retrieval Speed...")
        results['speed'] = self.measure_retrieval_speed()
        
        # 3. Retrieval Quality Metrics
        print("\n[3/7] Calculating Retrieval Quality...")
        results['quality'] = self.measure_retrieval_quality()
        
        # 4. Embedding Quality
        print("\n[4/7] Analyzing Embedding Quality...")
        results['embedding_quality'] = self.analyze_embedding_quality()
        
        # 5. Context Relevance
        print("\n[5/7] Measuring Context Relevance...")
        results['relevance'] = self.measure_context_relevance()
        
        # 6. Failure Analysis
        print("\n[6/7] Performing Failure Analysis...")
        results['failures'] = self.analyze_failures()
        
        # 7. Data Coverage
        print("\n[7/7] Analyzing Data Coverage...")
        results['coverage'] = self.analyze_data_coverage()
        
        # Generate report
        report = self.generate_report(results)
        
        if output_dir:
            self.save_report(results, report, output_dir)
        
        return results
    
    def analyze_index_stats(self) -> Dict:
        """Analyze FAISS index statistics"""
        stats = {
            'total_vectors': self.faiss_index.ntotal,
            'dimension': self.faiss_index.d,
            'index_type': type(self.faiss_index).__name__,
        }
        
        # Calculate storage size
        from rag_faiss.config import FAISS_INDEX_PATH, PICKLES_DIR
        import os
        
        index_size_mb = os.path.getsize(FAISS_INDEX_PATH) / (1024 * 1024)
        
        pickle_size_mb = 0
        for file in os.listdir(PICKLES_DIR):
            pickle_size_mb += os.path.getsize(os.path.join(PICKLES_DIR, file)) / (1024 * 1024)
        
        stats['index_size_mb'] = round(index_size_mb, 2)
        stats['pickles_size_mb'] = round(pickle_size_mb, 2)
        stats['total_size_mb'] = round(index_size_mb + pickle_size_mb, 2)
        
        print(f"  ✓ Total Vectors: {stats['total_vectors']}")
        print(f"  ✓ Dimension: {stats['dimension']}")
        print(f"  ✓ Index Type: {stats['index_type']}")
        print(f"  ✓ Total Size: {stats['total_size_mb']} MB")
        
        return stats
    
    def measure_retrieval_speed(self, num_queries: int = 20) -> Dict:
        """Measure retrieval speed with detailed breakdown"""
        queries = [sample["question"] for sample in self.test_data[:num_queries]]
        
        embedding_times = []
        search_times = []
        total_times = []
        
        for query in queries:
            # Total time
            start = time.perf_counter()
            
            # Embedding time
            embed_start = time.perf_counter()
            query_vec = retriever._embed_query(query)
            embed_time = (time.perf_counter() - embed_start) * 1000
            embedding_times.append(embed_time)
            
            # Search time
            search_start = time.perf_counter()
            distances, ids = self.faiss_index.search(query_vec, TOP_K)
            search_time = (time.perf_counter() - search_start) * 1000
            search_times.append(search_time)
            
            total_time = (time.perf_counter() - start) * 1000
            total_times.append(total_time)
        
        stats = {
            'embedding_ms': {
                'mean': round(np.mean(embedding_times), 2),
                'median': round(np.median(embedding_times), 2),
                'min': round(np.min(embedding_times), 2),
                'max': round(np.max(embedding_times), 2),
                'p95': round(np.percentile(embedding_times, 95), 2)
            },
            'search_ms': {
                'mean': round(np.mean(search_times), 2),
                'median': round(np.median(search_times), 2),
                'min': round(np.min(search_times), 2),
                'max': round(np.max(search_times), 2),
                'p95': round(np.percentile(search_times, 95), 2)
            },
            'total_ms': {
                'mean': round(np.mean(total_times), 2),
                'median': round(np.median(total_times), 2),
                'min': round(np.min(total_times), 2),
                'max': round(np.max(total_times), 2),
                'p95': round(np.percentile(total_times, 95), 2)
            }
        }
        
        print(f"  ✓ Embedding: {stats['embedding_ms']['mean']}ms avg")
        print(f"  ✓ Search: {stats['search_ms']['mean']}ms avg")
        print(f"  ✓ Total: {stats['total_ms']['mean']}ms avg")
        
        return stats
    
    def measure_retrieval_quality(self) -> Dict:
        """Measure retrieval quality with Precision, Recall, MRR, NDCG"""
        
        precisions_at_k = {k: [] for k in [1, 3, 5]}
        recalls_at_k = {k: [] for k in [1, 3, 5]}
        mrr_scores = []
        ndcg_scores = []
        
        for sample in self.test_data:
            question = sample["question"]
            expected_sources = sample.get("contexts", [])
            
            # Retrieve
            result = retriever.retrieve(question, top_k=5)
            retrieved_sources = result["sources"]
            
            # Calculate metrics for each k
            for k in [1, 3, 5]:
                top_k_sources = retrieved_sources[:k]
                
                # Precision@K
                relevant_retrieved = sum(1 for src in top_k_sources if any(exp in src for exp in expected_sources))
                precision = relevant_retrieved / k if k > 0 else 0
                precisions_at_k[k].append(precision)
                
                # Recall@K
                recall = relevant_retrieved / len(expected_sources) if expected_sources else 0
                recalls_at_k[k].append(recall)
            
            # MRR (Mean Reciprocal Rank)
            rank = None
            for i, src in enumerate(retrieved_sources, 1):
                if any(exp in src for exp in expected_sources):
                    rank = i
                    break
            mrr_scores.append(1.0 / rank if rank else 0.0)
            
            # Simplified NDCG@5
            relevance = [1 if any(exp in src for exp in expected_sources) else 0 
                        for src in retrieved_sources[:5]]
            dcg = sum((2**rel - 1) / np.log2(i + 2) for i, rel in enumerate(relevance))
            ideal_relevance = sorted(relevance, reverse=True)
            idcg = sum((2**rel - 1) / np.log2(i + 2) for i, rel in enumerate(ideal_relevance))
            ndcg = dcg / idcg if idcg > 0 else 0.0
            ndcg_scores.append(ndcg)
        
        metrics = {
            'precision': {f'@{k}': round(np.mean(precisions_at_k[k]), 4) for k in [1, 3, 5]},
            'recall': {f'@{k}': round(np.mean(recalls_at_k[k]), 4) for k in [1, 3, 5]},
            'mrr': round(np.mean(mrr_scores), 4),
            'ndcg@5': round(np.mean(ndcg_scores), 4)
        }
        
        print(f"  ✓ Precision@1: {metrics['precision']['@1']}")
        print(f"  ✓ Precision@3: {metrics['precision']['@3']}")
        print(f"  ✓ Recall@3: {metrics['recall']['@3']}")
        print(f"  ✓ MRR: {metrics['mrr']}")
        print(f"  ✓ NDCG@5: {metrics['ndcg@5']}")
        
        return metrics
    
    def analyze_embedding_quality(self) -> Dict:
        """Analyze embedding quality and similarity distributions"""
        
        queries = [sample["question"] for sample in self.test_data[:20]]
        
        all_similarities = []
        top1_similarities = []
        
        for query in queries:
            query_vec = retriever._embed_query(query)
            distances, ids = self.faiss_index.search(query_vec, TOP_K)
            
            # Distances are cosine similarities (inner product after normalization)
            similarities = distances[0].tolist()
            all_similarities.extend(similarities)
            if similarities:
                top1_similarities.append(similarities[0])
        
        stats = {
            'top1_similarity': {
                'mean': round(np.mean(top1_similarities), 4),
                'median': round(np.median(top1_similarities), 4),
                'min': round(np.min(top1_similarities), 4),
                'max': round(np.max(top1_similarities), 4)
            },
            'all_similarities': {
                'mean': round(np.mean(all_similarities), 4),
                'median': round(np.median(all_similarities), 4),
                'std': round(np.std(all_similarities), 4)
            }
        }
        
        print(f"  ✓ Top-1 Avg Similarity: {stats['top1_similarity']['mean']}")
        print(f"  ✓ Top-1 Min Similarity: {stats['top1_similarity']['min']}")
        print(f"  ✓ All Results Avg: {stats['all_similarities']['mean']}")
        
        return stats
    
    def measure_context_relevance(self) -> Dict:
        """Measure semantic relevance of retrieved contexts to queries"""
        
        relevance_scores = []
        
        for sample in self.test_data[:20]:
            question = sample["question"]
            
            # Embed query
            query_vec = retriever._embed_query(question)
            
            # Retrieve
            result = retriever.retrieve(question, top_k=3)
            context = result["context"]
            
            # Embed context
            context_vec = retriever._embed_query(context)
            
            # Calculate cosine similarity
            similarity = np.dot(query_vec[0], context_vec[0])
            relevance_scores.append(float(similarity))
        
        stats = {
            'mean': round(np.mean(relevance_scores), 4),
            'median': round(np.median(relevance_scores), 4),
            'min': round(np.min(relevance_scores), 4),
            'max': round(np.max(relevance_scores), 4),
            'std': round(np.std(relevance_scores), 4)
        }
        
        print(f"  ✓ Query-Context Similarity: {stats['mean']} ± {stats['std']}")
        
        return stats
    
    def analyze_failures(self) -> Dict:
        """Identify and categorize retrieval failures"""
        
        failures = []
        low_confidence = []
        
        for sample in self.test_data:
            question = sample["question"]
            expected_sources = sample.get("contexts", [])
            
            result = retriever.retrieve(question, top_k=5)
            retrieved_sources = result["sources"]
            
            # Check if expected sources are in top-3
            top3_sources = retrieved_sources[:3]
            found = any(any(exp in src for exp in expected_sources) for src in top3_sources)
            
            if not found:
                failures.append({
                    'question': question,
                    'expected': expected_sources,
                    'retrieved': retrieved_sources[:3]
                })
            
            # Check confidence (embedding similarity)
            query_vec = retriever._embed_query(question)
            distances, _ = self.faiss_index.search(query_vec, 1)
            
            if distances[0][0] < 0.5:  # Threshold for low confidence
                low_confidence.append({
                    'question': question,
                    'similarity': float(distances[0][0])
                })
        
        stats = {
            'total_queries': len(self.test_data),
            'failed_retrievals': len(failures),
            'failure_rate': round(len(failures) / len(self.test_data), 4),
            'low_confidence_count': len(low_confidence),
            'examples': failures[:5]  # Top 5 failures
        }
        
        print(f"  ✓ Failed Retrievals: {stats['failed_retrievals']}/{stats['total_queries']}")
        print(f"  ✓ Failure Rate: {stats['failure_rate'] * 100:.2f}%")
        print(f"  ✓ Low Confidence: {stats['low_confidence_count']}")
        
        return stats
    
    def analyze_data_coverage(self) -> Dict:
        """Analyze how well the knowledge base covers test questions"""
        
        source_hits = defaultdict(int)
        
        for sample in self.test_data:
            question = sample["question"]
            result = retriever.retrieve(question, top_k=3)
            
            for source in result["sources"]:
                source_hits[source] += 1
        
        # Calculate coverage stats
        total_sources = len(KNOWLEDGE_FILES)
        used_sources = len(source_hits)
        
        stats = {
            'total_sources': total_sources,
            'used_sources': used_sources,
            'coverage_rate': round(used_sources / total_sources, 4),
            'source_distribution': dict(source_hits),
            'most_used': sorted(source_hits.items(), key=lambda x: x[1], reverse=True)[:5],
            'unused_sources': [f"{k}.txt" for k in KNOWLEDGE_FILES.keys() 
                              if f"{k}.txt" not in source_hits]
        }
        
        print(f"  ✓ Source Coverage: {used_sources}/{total_sources}")
        print(f"  ✓ Most Used: {stats['most_used'][0] if stats['most_used'] else 'N/A'}")
        
        return stats
    
    def generate_report(self, results: Dict) -> str:
        """Generate comprehensive diagnostic report"""
        
        report = []
        report.append("=" * 80)
        report.append("RAG SYSTEM DIAGNOSTIC REPORT")
        report.append("=" * 80)
        
        # Index Stats
        report.append("\n## 1. INDEX STATISTICS")
        report.append(f"Total Vectors: {results['index_stats']['total_vectors']}")
        report.append(f"Dimension: {results['index_stats']['dimension']}")
        report.append(f"Index Type: {results['index_stats']['index_type']}")
        report.append(f"Storage Size: {results['index_stats']['total_size_mb']} MB")
        
        # Speed
        report.append("\n## 2. RETRIEVAL SPEED")
        report.append(f"Embedding Time: {results['speed']['embedding_ms']['mean']}ms avg")
        report.append(f"Search Time: {results['speed']['search_ms']['mean']}ms avg")
        report.append(f"Total Time: {results['speed']['total_ms']['mean']}ms avg")
        report.append(f"P95 Latency: {results['speed']['total_ms']['p95']}ms")
        
        # Quality
        report.append("\n## 3. RETRIEVAL QUALITY")
        report.append(f"Precision@1: {results['quality']['precision']['@1']}")
        report.append(f"Precision@3: {results['quality']['precision']['@3']}")
        report.append(f"Recall@3: {results['quality']['recall']['@3']}")
        report.append(f"MRR: {results['quality']['mrr']}")
        report.append(f"NDCG@5: {results['quality']['ndcg@5']}")
        
        # Embedding Quality
        report.append("\n## 4. EMBEDDING QUALITY")
        report.append(f"Top-1 Avg Similarity: {results['embedding_quality']['top1_similarity']['mean']}")
        report.append(f"Top-1 Min Similarity: {results['embedding_quality']['top1_similarity']['min']}")
        
        # Context Relevance
        report.append("\n## 5. CONTEXT RELEVANCE")
        report.append(f"Query-Context Similarity: {results['relevance']['mean']} ± {results['relevance']['std']}")
        
        # Failures
        report.append("\n## 6. FAILURE ANALYSIS")
        report.append(f"Failed Retrievals: {results['failures']['failed_retrievals']}/{results['failures']['total_queries']}")
        report.append(f"Failure Rate: {results['failures']['failure_rate'] * 100:.2f}%")
        
        if results['failures']['examples']:
            report.append("\nFailed Examples:")
            for i, fail in enumerate(results['failures']['examples'][:3], 1):
                report.append(f"\n  {i}. Question: {fail['question']}")
                report.append(f"     Expected: {fail['expected']}")
                report.append(f"     Retrieved: {fail['retrieved']}")
        
        # Coverage
        report.append("\n## 7. DATA COVERAGE")
        report.append(f"Source Coverage: {results['coverage']['used_sources']}/{results['coverage']['total_sources']}")
        report.append(f"Coverage Rate: {results['coverage']['coverage_rate'] * 100:.2f}%")
        
        if results['coverage']['most_used']:
            report.append("\nMost Used Sources:")
            for src, count in results['coverage']['most_used']:
                report.append(f"  - {src}: {count} hits")
        
        if results['coverage']['unused_sources']:
            report.append("\nUnused Sources:")
            for src in results['coverage']['unused_sources']:
                report.append(f"  - {src}")
        
        # Recommendations
        report.append("\n## RECOMMENDATIONS")
        
        # Speed recommendations
        if results['speed']['total_ms']['mean'] > 500:
            report.append("\n⚠️  HIGH LATENCY DETECTED")
            if results['speed']['embedding_ms']['mean'] > 400:
                report.append("  - Embedding time is high. Consider caching common queries.")
            if results['speed']['search_ms']['mean'] > 50:
                report.append("  - FAISS search is slow. Try increasing HNSW_EF_SEARCH or using GPU index.")
        
        # Quality recommendations
        if results['quality']['precision']['@3'] < 0.7:
            report.append("\n⚠️  LOW PRECISION DETECTED")
            report.append("  - Retrieval is not precise. Consider:")
            report.append("    1. Smaller chunk size for better granularity")
            report.append("    2. Query expansion (add synonyms, keywords)")
            report.append("    3. Re-ranking with cross-encoder")
        
        if results['quality']['recall']['@3'] < 0.5:
            report.append("\n⚠️  LOW RECALL DETECTED")
            report.append("  - Missing relevant documents. Consider:")
            report.append("    1. Increasing TOP_K")
            report.append("    2. Better chunking strategy")
            report.append("    3. Hybrid search (BM25 + semantic)")
        
        # Embedding quality
        if results['embedding_quality']['top1_similarity']['mean'] < 0.5:
            report.append("\n⚠️  LOW EMBEDDING SIMILARITY")
            report.append("  - Embeddings are not capturing semantic meaning well.")
            report.append("  - Consider fine-tuning embeddings on domain data.")
        
        # Coverage issues
        if results['coverage']['coverage_rate'] < 0.8:
            report.append("\n⚠️  LOW DATA COVERAGE")
            report.append(f"  - Only {results['coverage']['used_sources']}/{results['coverage']['total_sources']} sources are being retrieved.")
            report.append("  - Some knowledge files may need better chunking or more content.")
        
        report.append("\n" + "=" * 80)
        
        return "\n".join(report)
    
    def save_report(self, results: Dict, report: str, output_dir: str):
        """Save diagnostic results"""
        os.makedirs(output_dir, exist_ok=True)
        
        # Save JSON results
        json_file = os.path.join(output_dir, "rag_diagnostic.json")
        with open(json_file, 'w', encoding='utf-8') as f:
            json.dump(results, f, indent=2, default=str)
        print(f"\n✓ Saved results to {json_file}")
        
        # Save text report
        report_file = os.path.join(output_dir, "rag_diagnostic_report.txt")
        with open(report_file, 'w', encoding='utf-8') as f:
            f.write(report)
        print(f"✓ Saved report to {report_file}")


def main():
    test_dataset = os.path.join(
        Path(__file__).parent,
        "test_dataset.json"
    )
    
    output_dir = os.path.join(
        Path(__file__).parent,
        "reports",
        "rag_diagnostic"
    )
    
    diagnostic = RAGDiagnostic(test_dataset)
    results = diagnostic.run_full_diagnostic(output_dir)
    
    print("\n" + "=" * 80)
    print("DIAGNOSTIC COMPLETE")
    print("=" * 80)


if __name__ == "__main__":
    main()
