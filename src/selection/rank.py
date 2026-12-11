from __future__ import annotations

from datetime import date
import math

from ..config import LibraryConfig
from ..metadata.normalize import Publication


def rank_score(publication: Publication, config: LibraryConfig, *, current_year: int | None = None) -> float:
    """Metadata-only pilot score; only observed components enter the denominator."""

    current_year = current_year or date.today().year
    weights = config.selection_weights
    components: list[tuple[float, float]] = []
    if publication.citation_count is not None:
        citation_score = min(1.0, math.log1p(max(0, publication.citation_count)) / math.log1p(10_000))
        components.append((weights.get("citations", 0.0), citation_score))
    if publication.influential_citation_count is not None:
        influential_score = min(
            1.0,
            math.log1p(max(0, publication.influential_citation_count)) / math.log1p(1_000),
        )
        components.append((weights.get("influential_citations", 0.0), influential_score))
    if publication.is_open_access is not None:
        components.append((weights.get("open_access", 0.0), float(publication.is_open_access)))
    try:
        publication_year = int((publication.publication_date or "")[:4])
    except ValueError:
        publication_year = 0
    if publication_year:
        recency_score = max(0.0, min(1.0, 1.0 - max(0, current_year - publication_year) / 20))
        components.append((weights.get("recency", 0.0), recency_score))
    weight_total = sum(weight for weight, _ in components if weight > 0)
    if not weight_total:
        return 0.0
    return sum(weight * value for weight, value in components if weight > 0) / weight_total
