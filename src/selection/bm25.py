from __future__ import annotations

from collections import Counter
import math
import re
from typing import Iterable


TOKEN_PATTERN = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)?", re.IGNORECASE)


def tokenize(text: str) -> list[str]:
    return [token.casefold() for token in TOKEN_PATTERN.findall(text)]


class BM25Index:
    """Small in-memory BM25 index for a batch; large jobs should use DuckDB/Polars."""

    def __init__(self, documents: Iterable[str], *, k1: float = 1.5, b: float = 0.75) -> None:
        self.documents = [tokenize(document) for document in documents]
        self.k1 = k1
        self.b = b
        self.lengths = [len(document) for document in self.documents]
        self.average_length = sum(self.lengths) / max(1, len(self.lengths))
        self.term_frequencies = [Counter(document) for document in self.documents]
        self.document_frequencies: Counter[str] = Counter()
        for frequencies in self.term_frequencies:
            self.document_frequencies.update(frequencies.keys())

    def scores(self, query: str) -> list[float]:
        query_terms = tokenize(query)
        results: list[float] = []
        total_docs = max(1, len(self.documents))
        for frequencies, length in zip(self.term_frequencies, self.lengths):
            score = 0.0
            for term in query_terms:
                frequency = frequencies.get(term, 0)
                if not frequency:
                    continue
                doc_frequency = self.document_frequencies[term]
                inverse_frequency = math.log(1 + (total_docs - doc_frequency + 0.5) / (doc_frequency + 0.5))
                denominator = frequency + self.k1 * (1 - self.b + self.b * length / max(1, self.average_length))
                score += inverse_frequency * frequency * (self.k1 + 1) / denominator
            results.append(score)
        return results
