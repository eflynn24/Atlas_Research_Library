from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timezone
import json
from pathlib import Path
from typing import Any

from src.manifest.export import write_json_manifest, write_jsonl_manifest, write_simplified_manifest
from src.metadata.normalize import normalize_doi
from src.metadata.validate import validate_manifest_records
from src.selection.bm25 import BM25Index
from src.sources.openalex import OpenAlexAdapter


ROOT = Path(__file__).resolve().parents[1]
RAW_ROOT = ROOT / "data" / "raw_metadata" / "openalex_pilot"
OUTPUT = ROOT / "data" / "manifests" / "pilot_v1"
CHECKPOINT = ROOT / "data" / "checkpoints" / "pilot_state.json"


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _iter_raw(category_id: str):
    category_dir = RAW_ROOT / category_id
    for path in sorted(category_dir.glob("*.jsonl")):
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"Invalid JSON at {path}:{line_number}") from error
                yield record


def _short_id(value: str | None) -> str | None:
    return value.rstrip("/").rsplit("/", 1)[-1] if value else None


def _unique_key(record: dict[str, Any]) -> str | None:
    doi = normalize_doi(record.get("doi") or (record.get("ids") or {}).get("doi"))
    if doi:
        return doi
    return _short_id(record.get("id"))


def _source_topic_ids(record: dict[str, Any]) -> set[str]:
    return {
        topic_id
        for topic in record.get("topics", record.get("openalex_topics", []))
        if (topic_id := _short_id(topic.get("id")))
    }


def process() -> dict[str, Any]:
    taxonomy = _read_json(ROOT / "config" / "taxonomy.json")
    selected_by_category: dict[str, list[dict[str, Any]]] = {}
    discovery_by_category: dict[str, list[dict[str, Any]]] = {}
    raw_counts: dict[str, int] = {}
    seen_keys: set[str] = set()
    seen_openalex: set[str] = set()
    topic_to_categories: dict[str, set[str]] = {}

    for category in taxonomy["categories"]:
        category_id = category["id"]
        for subtopic in category["subtopics"]:
            for topic in subtopic.get("openalex_topics", []):
                if float(topic.get("match_score", 0)) >= 0.62:
                    topic_to_categories.setdefault(str(topic["id"]), set()).add(category_id)

    for category in taxonomy["categories"]:
        category_id = category["id"]
        raw_records = [
            record for record in _iter_raw(category_id)
            if record.get("id") and record.get("title") and record.get("is_retracted") is not True
        ]
        raw_counts[category_id] = len(raw_records)
        unique_records: list[dict[str, Any]] = []
        category_keys: set[str] = set()
        for record in raw_records:
            openalex_id = _short_id(record.get("id"))
            unique_key = _unique_key(record)
            if not unique_key or unique_key in category_keys or unique_key in seen_keys or openalex_id in seen_openalex:
                continue
            category_keys.add(unique_key)
            seen_keys.add(unique_key)
            if openalex_id:
                seen_openalex.add(openalex_id)
            unique_records.append(record)

        subtopic_ids = {
            str(topic["id"]): subtopic["name"]
            for subtopic in category["subtopics"]
            for topic in subtopic.get("openalex_topics", [])
            if float(topic.get("match_score", 0)) >= 0.62
        }
        documents = []
        publications = []
        for record in unique_records:
            publication = OpenAlexAdapter.parse_record(record)
            topic_ids = _source_topic_ids(record)
            matched_subtopics = tuple(dict.fromkeys(
                subtopic_ids[topic_id] for topic_id in topic_ids if topic_id in subtopic_ids
            ))
            matching_categories = set().union(*(topic_to_categories.get(topic_id, set()) for topic_id in topic_ids)) if topic_ids else set()
            secondary = tuple(sorted(matching_categories - {category_id}))
            documents.append(" ".join((
                publication.title,
                publication.abstract or "",
                " ".join(publication.keywords),
                " ".join(str(topic.get("display_name") or "") for topic in publication.openalex_topics),
            )))
            publications.append((publication, matched_subtopics, secondary))

        query = " ".join(item["name"] for item in category["subtopics"])
        bm25_scores = BM25Index(documents).scores(query) if documents else []
        max_bm25 = max(bm25_scores, default=0.0)
        now_year = date.today().year
        scored: list[tuple[float, float, int, dict[str, Any]]] = []

        for index, ((publication, matched_subtopics, secondary), bm25) in enumerate(zip(publications, bm25_scores)):
            source_topics = [dict(topic) for topic in publication.openalex_topics]
            relevance_values = [
                float(topic.get("score")) for topic in source_topics
                if topic.get("id") and _short_id(str(topic["id"])) in subtopic_ids and topic.get("score") is not None
            ]
            relevance = max(relevance_values, default=None)
            percentile = publication.normalized_citation_percentile
            year = _year(publication.publication_date)
            recency = max(0.0, min(1.0, 1.0 - max(0, now_year - year) / 20)) if year else None
            components: list[tuple[float, float]] = []
            if relevance is not None:
                components.append((0.30, min(1.0, max(0.0, relevance))))
            if percentile is not None:
                components.append((0.20, min(1.0, max(0.0, float(percentile)))))
            if recency is not None:
                components.append((0.10, recency))
            composite = sum(weight * value for weight, value in components) / sum(weight for weight, _ in components) if components else None
            record = publication.to_manifest_record()
            record["publication_id"] = _short_id(publication.source_ids.get("openalex")) or publication.doi
            record["abstract"] = publication.abstract
            reference_values = publication.metadata.get("referenced_works") or []
            record["referenced_work_ids"] = [_short_id(str(value)) for value in reference_values if value]
            record["classification"].update({
                "primary_category": category_id,
                "secondary_categories": list(secondary),
                "subtopics": list(matched_subtopics),
            })
            record["metrics"].update({
                "bm25_score": bm25,
                "relevance_score": relevance,
                "composite_score": composite,
            })
            record["access"]["estimated_size_bytes"] = 20_000_000 if category_id == "technical_books" else 3_000_000
            record["selection"].update({
                "selected": True,
                "tier": None,
                "reason": (
                    "OpenAlex category-field and targeted full-text search; ranked using available observed topic relevance, "
                    "normalized citation percentile, recency and separately recorded BM25. Missing scoring components were not imputed."
                ),
            })
            scored.append((composite if composite is not None else -1.0, bm25, publication.citation_count or 0, record))

        scored.sort(key=lambda item: (-item[0], -item[1], -item[2], item[3].get("title") or ""))
        category_target = int(category.get("pilot_target_publications", 1000))
        chosen = [item[3] for item in scored[:category_target]]
        for priority, item in enumerate(scored, start=1):
            record = item[3]
            is_selected = priority <= category_target
            record["selection"]["selected"] = is_selected
            record["selection"]["status"] = "selected" if is_selected else "discovered"
            record["selection"]["priority_rank"] = priority
            if not is_selected:
                record["selection"]["reason"] = (
                    "Relevant metadata candidate ranked below the configured pilot selection limit; retained for review. "
                    "No full text was downloaded."
                )
        selected_by_category[category_id] = chosen
        discovery_by_category[category_id] = [item[3] for item in scored]

    all_records = [record for category in taxonomy["categories"] for record in selected_by_category.get(category["id"], [])]
    for category in taxonomy["categories"]:
        category_id = category["id"]
        folder = OUTPUT / category_id
        records = selected_by_category.get(category_id, [])
        write_json_manifest(folder / "manifest.json", records)
        write_jsonl_manifest(folder / "manifest.jsonl", records)
        write_simplified_manifest(folder / "identifiers.json", records)

    write_jsonl_manifest(OUTPUT / "master.jsonl", all_records)
    write_simplified_manifest(OUTPUT / "master_identifiers.json", all_records)
    write_jsonl_manifest(
        OUTPUT / "discovery_candidates.jsonl",
        [record for category in taxonomy["categories"] for record in discovery_by_category.get(category["id"], [])],
    )
    by_category = {key: len(value) for key, value in selected_by_category.items()}
    subtopic_coverage: dict[str, Any] = {}
    for category in taxonomy["categories"]:
        records = selected_by_category.get(category["id"], [])
        counts = Counter(subtopic for record in records for subtopic in record["classification"]["subtopics"])
        topic_ids = Counter(
            topic.get("id")
            for record in records
            for topic in record["classification"]["openalex_topics"]
            if topic.get("id")
        )
        subtopic_coverage[category["id"]] = {
            "selected_count": len(records),
            "target_count": int(category.get("pilot_target_publications", 1000)),
            "shortfall": max(0, int(category.get("pilot_target_publications", 1000)) - len(records)),
            "subtopic_counts": dict(sorted(counts.items())),
            "openalex_topic_counts": dict(sorted(topic_ids.items())),
        }
    summary = {
        "manifest_version": "pilot_v1",
        "snapshot_date": datetime.now(timezone.utc).date().isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_selected": len(all_records),
        "category_counts": by_category,
        "raw_candidate_counts": raw_counts,
        "estimated_storage_bytes": sum(int(r["access"].get("estimated_size_bytes") or 0) for r in all_records),
        "estimated_storage_basis": "3,000,000 bytes/publication; 20,000,000 bytes for technical books; estimates only, no files downloaded",
        "validation": validate_manifest_records(all_records),
        "metadata_quality": {
            "with_title": sum(bool(r.get("title")) for r in all_records),
            "with_stable_identifier": sum(any(v for v in r["identifiers"].values()) for r in all_records),
            "with_doi": sum(bool(r["identifiers"].get("doi")) for r in all_records),
            "with_authors": sum(bool(r.get("authors")) for r in all_records),
            "with_venue": sum(bool(r.get("venue")) for r in all_records),
            "with_citation_count": sum(r["metrics"].get("citation_count") is not None for r in all_records),
            "with_openalex_topics": sum(bool(r["classification"].get("openalex_topics")) for r in all_records),
            "with_bm25": sum(r["metrics"].get("bm25_score") is not None for r in all_records),
        },
        "subject_coverage": subtopic_coverage,
        "duplicate_policy": "Deduplicated across categories by DOI, then OpenAlex ID; one primary-category manifest per publication",
        "scoring_note": "Composite scores are weighted means of observed OpenAlex topic score, source-provided normalized citation percentile, and a recency indicator; weights are renormalized over available components. Venue, technical-depth, reproducibility, and foundational scores remain absent rather than fabricated.",
        "full_text_downloads": 0,
    }
    OUTPUT.mkdir(parents=True, exist_ok=True)
    _write_json(OUTPUT / "summary.json", summary)
    _write_json(OUTPUT / "coverage_report.json", {"categories": subtopic_coverage})
    _write_json(OUTPUT / "quality_report.json", summary["metadata_quality"] | {"validation": summary["validation"]})
    _write_json(OUTPUT / "manifest_metadata.json", {
        "manifest_version": "pilot_v1",
        "snapshot_date": summary["snapshot_date"],
        "retrieved_at": summary["generated_at"],
        "count": len(all_records),
        "manifest_schema": "research-library-publication-v1",
        "source": "OpenAlex",
        "full_text_downloads": 0,
    })
    checkpoint = _read_json(CHECKPOINT) if CHECKPOINT.exists() else {}
    checkpoint.update({
        "manifest_version": "pilot_v1",
        "processed_at": summary["generated_at"],
        "selected_by_category": by_category,
        "processing_complete": True,
    })
    _write_json(CHECKPOINT, checkpoint)
    return summary


def _year(value: str | None) -> int | None:
    try:
        return int(value[:4]) if value else None
    except (TypeError, ValueError):
        return None


if __name__ == "__main__":
    result = process()
    print(json.dumps({
        "manifest_version": result["manifest_version"],
        "snapshot_date": result["snapshot_date"],
        "total_selected": result["total_selected"],
        "category_counts": result["category_counts"],
        "raw_candidate_counts": result["raw_candidate_counts"],
        "estimated_storage_bytes": result["estimated_storage_bytes"],
        "validation": result["validation"],
        "metadata_quality": result["metadata_quality"],
        "shortfalls": {
            category: coverage["shortfall"]
            for category, coverage in result["subject_coverage"].items()
        },
        "full_text_downloads": result["full_text_downloads"],
    }, ensure_ascii=False, indent=2))
