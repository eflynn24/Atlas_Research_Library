from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import re
from typing import Any, Mapping


def normalize_doi(value: str | None) -> str | None:
    if not value:
        return None
    doi = value.strip().lower()
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi)
    doi = re.sub(r"^doi:", "", doi)
    return doi.rstrip(" .;,)") or None


def normalize_title(value: str) -> str:
    return " ".join(value.casefold().split())


def canonical_id_for(
    *,
    doi: str | None,
    source_ids: Mapping[str, str],
    title: str,
    publication_date: str | None,
) -> str:
    normalized_doi = normalize_doi(doi)
    if normalized_doi:
        return f"doi:{normalized_doi}"

    for source in ("openalex", "arxiv", "dblp", "pubmed", "semantic_scholar", "crossref"):
        source_id = source_ids.get(source)
        if source_id:
            return f"{source}:{source_id.strip().casefold()}"

    fingerprint = f"{normalize_title(title)}|{publication_date or ''}".encode("utf-8")
    return f"hash:{hashlib.sha256(fingerprint).hexdigest()}"


@dataclass(frozen=True, slots=True)
class Publication:
    """Normalized metadata for one logical publication.

    This model intentionally contains no local document path. A publication may
    be selected into a manifest before any full-text acquisition occurs.
    """

    title: str
    abstract: str | None = None
    publication_date: str | None = None
    publication_type: str | None = None
    doi: str | None = None
    source_ids: Mapping[str, str] = field(default_factory=dict)
    disciplines: tuple[str, ...] = ()
    authors: tuple[str, ...] = ()
    venue: str | None = None
    keywords: tuple[str, ...] = ()
    openalex_topics: tuple[Mapping[str, Any], ...] = ()
    arxiv_categories: tuple[str, ...] = ()
    primary_category: str | None = None
    secondary_categories: tuple[str, ...] = ()
    subtopics: tuple[str, ...] = ()
    citation_count: int | None = None
    influential_citation_count: int | None = None
    normalized_citation_percentile: float | None = None
    bm25_score: float | None = None
    relevance_score: float | None = None
    venue_score: float | None = None
    composite_score: float | None = None
    selected: bool = False
    selection_tier: str | None = None
    selection_reason: str | None = None
    priority_rank: int | None = None
    is_open_access: bool | None = None
    license: str | None = None
    open_access_urls: tuple[str, ...] = ()
    estimated_document_bytes: int | None = None
    actual_document_bytes: int | None = None
    download_status: str = "not_downloaded"
    metadata_sources: tuple[str, ...] = ()
    retrieved_at: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    canonical_id: str = ""

    def __post_init__(self) -> None:
        normalized_doi = normalize_doi(self.doi)
        object.__setattr__(self, "doi", normalized_doi)
        object.__setattr__(self, "title", " ".join(self.title.split()))
        object.__setattr__(self, "source_ids", dict(self.source_ids))
        object.__setattr__(self, "disciplines", tuple(dict.fromkeys(d.strip() for d in self.disciplines if d.strip())))
        object.__setattr__(self, "authors", tuple(dict.fromkeys(a.strip() for a in self.authors if a.strip())))
        object.__setattr__(self, "keywords", tuple(dict.fromkeys(k.strip() for k in self.keywords if k.strip())))
        object.__setattr__(self, "openalex_topics", tuple(dict(topic) for topic in self.openalex_topics))
        object.__setattr__(self, "arxiv_categories", tuple(dict.fromkeys(self.arxiv_categories)))
        object.__setattr__(self, "secondary_categories", tuple(dict.fromkeys(self.secondary_categories)))
        object.__setattr__(self, "subtopics", tuple(dict.fromkeys(self.subtopics)))
        object.__setattr__(self, "open_access_urls", tuple(dict.fromkeys(u.strip() for u in self.open_access_urls if u.strip())))
        if not self.metadata_sources:
            object.__setattr__(self, "metadata_sources", tuple(self.source_ids))
        if not self.canonical_id:
            object.__setattr__(
                self,
                "canonical_id",
                canonical_id_for(
                    doi=normalized_doi,
                    source_ids=self.source_ids,
                    title=self.title,
                    publication_date=self.publication_date,
                ),
            )

    def merge(self, other: "Publication") -> "Publication":
        """Merge enrichment from another source without losing existing data."""

        metadata = dict(self.metadata)
        metadata.update(other.metadata)
        source_ids = dict(self.source_ids)
        source_ids.update(other.source_ids)
        disciplines = tuple(dict.fromkeys((*self.disciplines, *other.disciplines)))
        urls = tuple(dict.fromkeys((*self.open_access_urls, *other.open_access_urls)))
        return Publication(
            title=self.title or other.title,
            abstract=self.abstract or other.abstract,
            publication_date=self.publication_date or other.publication_date,
            publication_type=self.publication_type or other.publication_type,
            doi=self.doi or other.doi,
            source_ids=source_ids,
            disciplines=disciplines,
            authors=tuple(dict.fromkeys((*self.authors, *other.authors))),
            venue=self.venue or other.venue,
            keywords=tuple(dict.fromkeys((*self.keywords, *other.keywords))),
            openalex_topics=tuple({str(topic.get("id")): topic for topic in (*self.openalex_topics, *other.openalex_topics)}.values()),
            arxiv_categories=tuple(dict.fromkeys((*self.arxiv_categories, *other.arxiv_categories))),
            primary_category=self.primary_category or other.primary_category,
            secondary_categories=tuple(dict.fromkeys((*self.secondary_categories, *other.secondary_categories))),
            subtopics=tuple(dict.fromkeys((*self.subtopics, *other.subtopics))),
            citation_count=_max_known(self.citation_count, other.citation_count),
            influential_citation_count=_max_known(self.influential_citation_count, other.influential_citation_count),
            normalized_citation_percentile=self.normalized_citation_percentile or other.normalized_citation_percentile,
            bm25_score=self.bm25_score or other.bm25_score,
            relevance_score=self.relevance_score or other.relevance_score,
            venue_score=self.venue_score or other.venue_score,
            composite_score=self.composite_score or other.composite_score,
            selected=self.selected or other.selected,
            selection_tier=self.selection_tier or other.selection_tier,
            selection_reason=self.selection_reason or other.selection_reason,
            priority_rank=self.priority_rank or other.priority_rank,
            is_open_access=(
                True
                if self.is_open_access is True or other.is_open_access is True
                else self.is_open_access if self.is_open_access is not None else other.is_open_access
            ),
            license=self.license or other.license,
            open_access_urls=urls,
            estimated_document_bytes=self.estimated_document_bytes or other.estimated_document_bytes,
            actual_document_bytes=self.actual_document_bytes or other.actual_document_bytes,
            download_status=self.download_status if self.download_status != "not_downloaded" else other.download_status,
            metadata_sources=tuple(dict.fromkeys((*self.metadata_sources, *other.metadata_sources))),
            retrieved_at=self.retrieved_at or other.retrieved_at,
            metadata=metadata,
            canonical_id=self.canonical_id,
        )

    def to_manifest_record(self) -> dict[str, Any]:
        """Serialize to the stable Phase 3 publication-manifest schema."""

        identifiers = {name: self.source_ids.get(name) for name in (
            "openalex", "semantic_scholar", "arxiv", "dblp", "pubmed", "isbn"
        )}
        identifiers["pmid"] = self.source_ids.get("pmid") or self.source_ids.get("pubmed")
        identifiers.pop("pubmed", None)
        identifiers["doi"] = self.doi
        return {
            "publication_id": self.source_ids.get("openalex") or self.doi or self.canonical_id,
            "title": self.title or None,
            "authors": list(self.authors),
            "publication_year": _publication_year(self.publication_date),
            "publication_type": self.publication_type,
            "venue": self.venue,
            "identifiers": identifiers,
            "classification": {
                "primary_category": self.primary_category,
                "secondary_categories": list(self.secondary_categories),
                "subtopics": list(self.subtopics),
                "openalex_topics": [dict(topic) for topic in self.openalex_topics],
                "arxiv_categories": list(self.arxiv_categories),
                "keywords": list(self.keywords),
            },
            "metrics": {
                "citation_count": self.citation_count,
                "normalized_citation_percentile": self.normalized_citation_percentile,
                "bm25_score": self.bm25_score,
                "relevance_score": self.relevance_score,
                "venue_score": self.venue_score,
                "composite_score": self.composite_score,
            },
            "selection": {
                "selected": self.selected,
                "tier": self.selection_tier,
                "reason": self.selection_reason,
                "priority_rank": self.priority_rank,
            },
            "access": {
                "open_access": self.is_open_access,
                "license": self.license,
                "authorized_locations": list(self.open_access_urls),
                "estimated_size_bytes": self.estimated_document_bytes,
                "actual_size_bytes": self.actual_document_bytes,
                "download_status": self.download_status,
            },
            "provenance": {
                "metadata_sources": list(self.metadata_sources),
                "retrieved_at": self.retrieved_at,
            },
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_id": self.canonical_id,
            "title": self.title,
            "abstract": self.abstract,
            "publication_date": self.publication_date,
            "publication_type": self.publication_type,
            "doi": self.doi,
            "source_ids": dict(self.source_ids),
            "disciplines": list(self.disciplines),
            "citation_count": self.citation_count,
            "influential_citation_count": self.influential_citation_count,
            "is_open_access": self.is_open_access,
            "open_access_urls": list(self.open_access_urls),
            "estimated_document_bytes": self.estimated_document_bytes,
            "metadata": dict(self.metadata),
        }


def _max_known(first: int | None, second: int | None) -> int | None:
    if first is None:
        return second
    if second is None:
        return first
    return max(first, second)


def _publication_year(value: str | None) -> int | None:
    try:
        return int(value[:4]) if value else None
    except (TypeError, ValueError):
        return None
