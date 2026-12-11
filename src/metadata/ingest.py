from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Iterator, TextIO

from .normalize import Publication
from ..sources.openalex import OpenAlexAdapter


def _open_text(path: str | Path) -> TextIO:
    source = Path(path)
    if source.suffix == ".gz":
        return gzip.open(source, "rt", encoding="utf-8")
    return source.open("r", encoding="utf-8")


def iter_openalex_snapshot(path: str | Path) -> Iterator[Publication]:
    """Stream an OpenAlex JSONL or JSONL.GZ snapshot without loading it in memory."""

    with _open_text(path) as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON at {path}:{line_number}") from error
            yield OpenAlexAdapter.parse_record(record)


def iter_normalized_jsonl(path: str | Path) -> Iterator[Publication]:
    """Stream the platform's own normalized JSONL export format."""

    with _open_text(path) as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON at {path}:{line_number}") from error
            yield Publication(
                canonical_id=record.get("canonical_id", ""),
                title=record.get("title") or "Untitled",
                abstract=record.get("abstract"),
                publication_date=record.get("publication_date"),
                publication_type=record.get("publication_type"),
                doi=(record.get("identifiers") or {}).get("doi") or record.get("doi"),
                source_ids=(record.get("identifiers") or record.get("source_ids", {})),
                disciplines=tuple((record.get("classification") or {}).get("secondary_categories", record.get("disciplines", ()))),
                authors=tuple(record.get("authors", ())),
                venue=record.get("venue"),
                keywords=tuple((record.get("classification") or {}).get("keywords", ())),
                openalex_topics=tuple((record.get("classification") or {}).get("openalex_topics", ())),
                arxiv_categories=tuple((record.get("classification") or {}).get("arxiv_categories", ())),
                primary_category=(record.get("classification") or {}).get("primary_category"),
                secondary_categories=tuple((record.get("classification") or {}).get("secondary_categories", ())),
                subtopics=tuple((record.get("classification") or {}).get("subtopics", ())),
                citation_count=(record.get("metrics") or {}).get("citation_count", record.get("citation_count")),
                normalized_citation_percentile=(record.get("metrics") or {}).get("normalized_citation_percentile"),
                bm25_score=(record.get("metrics") or {}).get("bm25_score"),
                relevance_score=(record.get("metrics") or {}).get("relevance_score"),
                venue_score=(record.get("metrics") or {}).get("venue_score"),
                composite_score=(record.get("metrics") or {}).get("composite_score"),
                selected=(record.get("selection") or {}).get("selected", False),
                selection_tier=(record.get("selection") or {}).get("tier"),
                selection_reason=(record.get("selection") or {}).get("reason"),
                priority_rank=(record.get("selection") or {}).get("priority_rank"),
                is_open_access=(record.get("access") or {}).get("open_access", record.get("is_open_access")),
                license=(record.get("access") or {}).get("license"),
                open_access_urls=tuple((record.get("access") or {}).get("authorized_locations", record.get("open_access_urls", ()))),
                estimated_document_bytes=(record.get("access") or {}).get("estimated_size_bytes", record.get("estimated_document_bytes")),
                actual_document_bytes=(record.get("access") or {}).get("actual_size_bytes"),
                download_status=(record.get("access") or {}).get("download_status", "not_downloaded"),
                metadata_sources=tuple((record.get("provenance") or {}).get("metadata_sources", ())),
                retrieved_at=(record.get("provenance") or {}).get("retrieved_at"),
                metadata=record.get("metadata", {}),
            )


def ingest_openalex_snapshot(path: str | Path, store: object, *, limit: int | None = None) -> int:
    """Stream and upsert a snapshot through a store implementing upsert_many."""

    records = iter_openalex_snapshot(path)
    if limit is not None:
        if limit < 0:
            raise ValueError("limit must be non-negative")
        records = (record for index, record in enumerate(records) if index < limit)
    return store.upsert_many(records)  # type: ignore[attr-defined,no-any-return]
