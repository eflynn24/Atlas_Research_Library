from __future__ import annotations

from typing import Iterable

from .normalize import Publication


def deduplicate_publications(records: Iterable[Publication]) -> list[Publication]:
    """Merge records by verified DOI/source ID without retaining source duplicates."""

    by_canonical_id: dict[str, Publication] = {}
    source_index: dict[tuple[str, str], str] = {}
    doi_index: dict[str, str] = {}
    for record in records:
        matched_id = doi_index.get(record.doi or "") if record.doi else None
        if matched_id is None:
            matched_id = next(
                (source_index[(source, identifier)] for source, identifier in record.source_ids.items()
                 if (source, identifier) in source_index),
                None,
            )
        if matched_id and matched_id in by_canonical_id:
            merged = by_canonical_id[matched_id].merge(record)
            by_canonical_id[matched_id] = merged
            canonical_id = matched_id
        else:
            canonical_id = record.canonical_id
            by_canonical_id[canonical_id] = record
        if record.doi:
            doi_index[record.doi] = canonical_id
        for source, identifier in record.source_ids.items():
            source_index[(source, identifier)] = canonical_id
    return list(by_canonical_id.values())
