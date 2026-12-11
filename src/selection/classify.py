from __future__ import annotations

from dataclasses import dataclass

from ..config import LibraryConfig
from ..metadata.normalize import Publication


@dataclass(frozen=True, slots=True)
class Classification:
    primary_category: str | None
    secondary_categories: tuple[str, ...]
    evidence: tuple[str, ...]


def classify_publication(publication: Publication, config: LibraryConfig) -> Classification:
    matches = config.category_for((*publication.disciplines, *publication.keywords))
    if not matches:
        return Classification(None, (), ())
    return Classification(matches[0], tuple(matches[1:]), tuple(publication.disciplines))
