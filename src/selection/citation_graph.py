from __future__ import annotations

from collections import Counter
from typing import Iterable


class CitationGraph:
    """Compact citation edges keyed by stable publication IDs."""

    def __init__(self) -> None:
        self.references: dict[str, set[str]] = {}

    def add(self, publication_id: str, referenced_ids: Iterable[str]) -> None:
        self.references.setdefault(publication_id, set()).update(
            referenced_id for referenced_id in referenced_ids if referenced_id and referenced_id != publication_id
        )

    def incoming_counts(self) -> Counter[str]:
        counts: Counter[str] = Counter()
        for targets in self.references.values():
            counts.update(targets)
        return counts

    def related(self, publication_id: str, *, limit: int = 25) -> list[str]:
        seeds = self.references.get(publication_id, set())
        candidates = Counter()
        for source_id, references in self.references.items():
            if source_id != publication_id:
                candidates.update(seeds & references)
        return [identifier for identifier, _ in candidates.most_common(limit)]
