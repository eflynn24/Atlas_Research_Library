from __future__ import annotations

from datetime import date

from ..metadata.normalize import Publication


def publication_tier(publication: Publication, *, current_year: int | None = None) -> str:
    """Assign a descriptive tier only when source metadata supports it."""

    current_year = current_year or date.today().year
    title_and_type = f"{publication.title} {publication.publication_type or ''}".casefold()
    if any(term in title_and_type for term in ("systematic review", "meta-analysis", "survey", "review")):
        return "survey_review"
    if publication.citation_count is not None and publication.citation_count >= 1000:
        return "established_influential"
    try:
        year = int((publication.publication_date or "")[:4])
    except ValueError:
        year = 0
    if year and year >= current_year - 3:
        return "recent_development"
    if publication.influential_citation_count is not None and publication.influential_citation_count > 0:
        return "foundational_candidate"
    return "specialized"
