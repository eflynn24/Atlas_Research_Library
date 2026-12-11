from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Iterable

from .export import write_json_manifest, write_jsonl_manifest, write_simplified_manifest
from ..metadata.validate import validate_manifest_records


def generate_pilot_manifests(
    records: Iterable[dict[str, Any]],
    output_dir: str | Path,
    *,
    version: str,
    snapshot_date: str,
) -> dict[str, Any]:
    output = Path(output_dir)
    materialized = list(records)
    by_category: dict[str, list[dict[str, Any]]] = {}
    for record in materialized:
        category = record.get("classification", {}).get("primary_category")
        if category:
            by_category.setdefault(str(category), []).append(record)
    category_counts: dict[str, int] = {}
    for category, category_records in by_category.items():
        category_dir = output / category
        write_json_manifest(category_dir / "manifest.json", category_records)
        write_jsonl_manifest(category_dir / "manifest.jsonl", category_records)
        write_simplified_manifest(category_dir / "identifiers.json", category_records)
        category_counts[category] = len(category_records)
    write_jsonl_manifest(output / "master.jsonl", materialized)
    write_simplified_manifest(output / "master_identifiers.json", materialized)
    summary = {
        "manifest_version": version,
        "snapshot_date": snapshot_date,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_selected": len(materialized),
        "category_counts": dict(sorted(category_counts.items())),
        "estimated_storage_bytes": sum(
            int(record.get("access", {}).get("estimated_size_bytes") or 0)
            for record in materialized
        ),
        "validation": validate_manifest_records(materialized),
        "metadata_quality": {
            "with_title": sum(bool(record.get("title")) for record in materialized),
            "with_stable_identifier": sum(
                any(value for value in record.get("identifiers", {}).values()) for record in materialized
            ),
            "with_doi": sum(bool(record.get("identifiers", {}).get("doi")) for record in materialized),
            "with_authors": sum(bool(record.get("authors")) for record in materialized),
            "with_openalex_topics": sum(bool(record.get("classification", {}).get("openalex_topics")) for record in materialized),
        },
        "subject_coverage": {
            category: {"publication_count": count}
            for category, count in sorted(category_counts.items())
        },
        "full_text_downloads": 0,
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    metadata = {
        "manifest_version": version,
        "snapshot_date": snapshot_date,
        "retrieved_at": summary["generated_at"],
        "count": len(materialized),
        "manifest_schema": "research-library-publication-v1",
    }
    (output / "manifest_metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return summary
