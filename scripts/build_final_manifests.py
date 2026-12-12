from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import gzip
import json
import os
from pathlib import Path
import sys
from typing import Any, Iterable

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.process_textbooks import read_json, write_json, write_json_array, write_jsonl
from src.metadata.validate import validate_manifest_records


DATA_ROOT = Path(os.environ.get("LIBGEN_DATA_ROOT", ROOT / "data")).expanduser().resolve()
ARTICLE_ROOT = DATA_ROOT / "manifests" / "pilot_v1"
BOOK_ROOT = DATA_ROOT / "manifests" / "textbooks_v1"
OUTPUT = DATA_ROOT / "manifests" / "final_v1"
OVERRIDES = DATA_ROOT / "checkpoints" / "selection_decisions.jsonl"

RESEARCH_TYPES = {"article", "review", "conference-paper", "preprint", "conference-abstract", "editorial", "letter"}
BOOK_TYPES = {"book", "book-chapter", "reference-entry", "book-review"}
DOC_TYPES = {"standard", "technical-report", "manual", "specification"}


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.is_file():
        return rows
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as error:
                    raise ValueError(f"Invalid JSONL at {path}:{line_number}") from error
    return rows


def stable_key(record: dict[str, Any]) -> str:
    ids = record.get("identifiers", {})
    return str(ids.get("doi") or ids.get("openalex") or ids.get("isbn") or record.get("publication_id") or "")


def apply_overrides(records: list[dict[str, Any]]) -> None:
    from src.selection.overrides import load_selection_overrides

    decisions, _ = load_selection_overrides(DATA_ROOT)
    for record in records:
        override = decisions.get(str(record.get("publication_id")))
        if not override:
            continue
        if override.get("status") in {"discovered", "shortlisted", "selected", "excluded", "needs_review", "unavailable"}:
            status = str(override["status"])
            record.setdefault("selection", {})["status"] = status
            record["selection"]["selected"] = status == "selected"
        elif "selected" in override:
            record.setdefault("selection", {})["selected"] = bool(override["selected"])
            record["selection"]["status"] = "selected" if override["selected"] else "excluded"
        if override.get("priority") is not None:
            record.setdefault("selection", {})["priority_rank"] = int(override["priority"])
        if override.get("category"):
            record.setdefault("classification", {})["primary_category"] = str(override["category"])
        if isinstance(override.get("subtopics"), list):
            record.setdefault("classification", {})["subtopics"] = [str(item) for item in override["subtopics"] if str(item)]
        if "reason" in override:
            selection = record.setdefault("selection", {})
            if override.get("reason"):
                selection["reason"] = str(override["reason"])
            else:
                selection.pop("reason", None)
        record.setdefault("selection", {})["manual_override"] = True


def simplified(records: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    output = []
    for index, record in enumerate(records, 1):
        identifiers = record.get("identifiers", {})
        output.append({
            "id": identifiers.get("openalex") or identifiers.get("doi") or identifiers.get("isbn") or record.get("publication_id"),
            "title": record.get("title"),
            "doi": identifiers.get("doi"),
            "category": record.get("classification", {}).get("primary_category"),
            "priority": index,
        })
    return output


def assign_resource_type(record: dict[str, Any], is_technical_search: bool = False) -> str:
    raw_type = str(record.get("publication_type") or "other").casefold()
    if record.get("resource_type") == "textbook":
        return "textbook"
    if raw_type in RESEARCH_TYPES:
        return "research_article"
    if raw_type in BOOK_TYPES:
        return {
            "book": "research_book_candidate" if is_technical_search else "book_record",
            "book-chapter": "book_chapter",
            "reference-entry": "reference_entry",
            "book-review": "book_review",
        }[raw_type]
    if raw_type in DOC_TYPES:
        return "technical_documentation"
    return "other_research"


def normalize_article(record: dict[str, Any], category_id: str) -> dict[str, Any]:
    row = dict(record)
    row["resource_type"] = assign_resource_type(row, is_technical_search=category_id == "technical_books")
    row["document_type"] = row.get("publication_type") or "unknown"
    row.setdefault("selection", {})["status"] = row["selection"].get("status") or ("selected" if row["selection"].get("selected") else "discovered")
    row.setdefault("book_metadata", None)
    return row


def generate() -> dict[str, Any]:
    taxonomy = read_json(ROOT / "config" / "taxonomy.json")
    article_records: list[dict[str, Any]] = []
    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for category in taxonomy["categories"]:
        category_id = category["id"]
        path = ARTICLE_ROOT / category_id / "manifest.jsonl"
        for record in load_jsonl(path):
            row = normalize_article(record, category_id)
            article_records.append(row)
            by_category[category_id].append(row)

    textbook_records = load_jsonl(BOOK_ROOT / "textbooks.jsonl")
    additions_path = DATA_ROOT / "catalog" / "catalog_additions.jsonl"
    catalog_additions = load_jsonl(additions_path) if additions_path.is_file() else []
    addition_by_id = {str(row.get("publication_id")): row for row in catalog_additions if row.get("publication_id")}
    textbook_records = [addition_by_id.get(str(row.get("publication_id")), row) for row in textbook_records]
    records: list[dict[str, Any]] = [*textbook_records, *article_records]
    known_ids = {str(row.get("publication_id")) for row in records if row.get("publication_id")}
    for addition in catalog_additions:
        publication_id = str(addition.get("publication_id") or "")
        if publication_id and publication_id not in known_ids:
            records.append(addition)
            known_ids.add(publication_id)
    selected_ids = set(known_ids)
    candidate_sources = [
        (ARTICLE_ROOT / "discovery_candidates.jsonl", "article"),
        (BOOK_ROOT / "discovery_candidates.jsonl", "book"),
    ]
    for candidate_path, source_kind in candidate_sources:
        if not candidate_path.exists():
            continue
        for candidate in load_jsonl(candidate_path):
            publication_id = str(candidate.get("publication_id") or "")
            if not publication_id or publication_id in known_ids:
                continue
            if source_kind == "article":
                category_id = str(candidate.get("classification", {}).get("primary_category") or "")
                candidate = normalize_article(candidate, category_id)
            elif candidate.get("selection", {}).get("selected"):
                # A verified textbook from an alternate edition/duplicate work group remains in discovery,
                # while the canonical-work decision in textbooks.jsonl owns the selected slot.
                candidate["selection"]["selected"] = False
                candidate["selection"]["status"] = "needs_review"
                candidate["selection"]["reason"] = "Alternate catalog record in an already selected canonical textbook work group; review its edition before selecting separately."
            known_ids.add(publication_id)
            records.append(candidate)
    apply_overrides(records)
    limits = yaml.safe_load((ROOT / "config" / "storage_limits.yaml").read_text(encoding="utf-8")) or {}
    storage_settings_path = DATA_ROOT / "checkpoints" / "storage_estimate_settings.json"
    storage_settings = read_json(storage_settings_path) if storage_settings_path.exists() else {}
    article_size = int(storage_settings.get("article_size_bytes", limits.get("default_estimated_article_bytes", 3_000_000)))
    book_size = int(storage_settings.get("book_size_bytes", limits.get("estimated_book_bytes", 20_000_000)))
    documentation_size = int(limits.get("default_estimated_documentation_bytes", 10_000_000))
    type_size = {
        "textbook": book_size, "research_article": article_size,
        "research_book_candidate": book_size, "book_record": book_size,
        "reference_entry": article_size, "book_chapter": article_size,
        "technical_documentation": documentation_size, "other_research": article_size,
        "book_review": article_size,
    }
    for row in records:
        row.setdefault("access", {})["estimated_size_bytes"] = type_size.get(str(row.get("resource_type")), article_size)
    selected = [row for row in records if row.get("selection", {}).get("selected")]

    types: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in selected:
        types[str(record.get("resource_type") or "other_research")].append(record)
    books = [*types.get("research_book_candidate", []), *types.get("book_record", []), *types.get("reference_entry", [])]
    research_articles = types.get("research_article", [])
    technical_documentation = types.get("technical_documentation", [])
    other_research = types.get("other_research", [])
    book_chapters = types.get("book_chapter", [])

    priority = {"textbook": 0, "research_article": 1, "research_book_candidate": 2, "book_record": 2, "reference_entry": 2, "book_chapter": 3, "technical_documentation": 4}
    def order_key(record: dict[str, Any]) -> tuple[Any, ...]:
        selection = record.get("selection", {})
        category = record.get("classification", {}).get("primary_category") or "zz"
        rank = selection.get("priority_rank")
        return (priority.get(record.get("resource_type"), 5), category, rank if rank is not None else 10**9, -(record.get("metrics", {}).get("composite_score") or 0), str(record.get("title") or "").casefold())

    master = sorted(selected, key=order_key)
    discovered_master = sorted(records, key=order_key)
    OUTPUT.mkdir(parents=True, exist_ok=True)

    # The master acquisition catalog contains selected rows only. Discovery rows remain available through the selection view.
    write_jsonl(OUTPUT / "master_catalog.jsonl", master)
    write_json_array(OUTPUT / "master_catalog.json", master)
    write_json_array(OUTPUT / "master_identifiers.json", simplified(master))
    write_jsonl(OUTPUT / "textbooks.jsonl", [row for row in master if row.get("resource_type") == "textbook"])
    write_json_array(OUTPUT / "textbooks.json", [row for row in master if row.get("resource_type") == "textbook"])
    write_jsonl(OUTPUT / "research_articles.jsonl", [row for row in master if row.get("resource_type") == "research_article"])
    write_json_array(OUTPUT / "research_articles.json", [row for row in master if row.get("resource_type") == "research_article"])
    write_jsonl(OUTPUT / "technical_documentation.jsonl", [row for row in master if row.get("resource_type") == "technical_documentation"])
    write_json_array(OUTPUT / "technical_documentation.json", [row for row in master if row.get("resource_type") == "technical_documentation"])
    write_json_array(OUTPUT / "reference_books.json", books)
    write_jsonl(OUTPUT / "other_research.jsonl", [row for row in master if row.get("resource_type") == "other_research"])
    write_jsonl(OUTPUT / "book_chapters.jsonl", [row for row in master if row.get("resource_type") == "book_chapter"])
    write_json(OUTPUT / "priority_textbooks.json", read_json(BOOK_ROOT / "priority_textbooks.json") if (BOOK_ROOT / "priority_textbooks.json").is_file() else [])
    write_json(OUTPUT / "textbook_editions.json", read_json(BOOK_ROOT / "textbook_editions.json") if (BOOK_ROOT / "textbook_editions.json").is_file() else [])

    category_counts: dict[str, dict[str, int]] = {}
    for category in taxonomy["categories"]:
        category_id = category["id"]
        category_rows = [row for row in selected if row.get("classification", {}).get("primary_category") == category_id]
        category_rows.sort(key=order_key)
        folder = OUTPUT / "categories" / category_id
        write_jsonl(folder / "manifest.jsonl", category_rows)
        write_json_array(folder / "manifest.json", category_rows)
        category_counts[category_id] = dict(Counter(str(row.get("resource_type")) for row in category_rows))

    counts = Counter(str(row.get("resource_type")) for row in selected)
    by_resource_storage = {key: sum(type_size.get(str(row.get("resource_type")), 3_000_000) for row in selected if row.get("resource_type") == key) for key in sorted(counts)}
    composition_storage = {
        "textbooks": by_resource_storage.get("textbook", 0),
        "research_articles": by_resource_storage.get("research_article", 0),
        "technical_documentation_and_reference": sum(by_resource_storage.get(key, 0) for key in (
            "technical_documentation", "research_book_candidate", "book_record", "reference_entry", "book_chapter", "book_review"
        )),
        "other_research": by_resource_storage.get("other_research", 0),
    }
    total_estimated_storage = sum(composition_storage.values())
    category_storage: dict[str, int] = {}
    category_quota: dict[str, float] = {}
    for category in taxonomy["categories"]:
        category_id = category["id"]
        rows = [row for row in selected if row.get("classification", {}).get("primary_category") == category_id]
        category_storage[category_id] = sum(type_size.get(str(row.get("resource_type")), 3_000_000) for row in rows)
        category_quota[category_id] = float(category.get("storage_quota_tb") or 0)

    storage = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "selected_record_count": len(selected),
        "estimated_total_bytes": total_estimated_storage,
        "estimated_total_gb_decimal": round(total_estimated_storage / 1_000_000_000, 3),
        "actual_document_bytes": 0,
        "documents_downloaded": 0,
        "planning_estimates_by_resource_type_bytes": by_resource_storage,
        "estimated_composition_bytes": composition_storage,
        "estimated_composition_percent": {key: round(value / max(1, total_estimated_storage) * 100, 2) for key, value in composition_storage.items()},
        "estimated_bytes_by_category": category_storage,
        "quotas_tb": category_quota,
        "category_quota_utilization_percent_estimated": {
            key: round((category_storage[key] / (quota * 1_000_000_000_000) * 100), 4) if quota else None
            for key, quota in category_quota.items()
        },
        "estimation_basis_bytes": type_size,
        "article_size_bytes": article_size,
        "book_size_bytes": book_size,
        "documentation_size_bytes": documentation_size,
        "note": "Planning estimates only. Article/reference size is user-configurable (2, 3, or 5 MB); books and technical documents use their configured estimates. No full-text documents were acquired; actual storage use is zero.",
    }
    selection_summary = {
        "manifest_version": "final_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "selected_count": len(selected),
        "discovered_count": len(records),
        "category_counts_by_resource_type": category_counts,
        "resource_type_counts": dict(counts),
        "selected_textbooks": counts["textbook"],
        "selected_research_articles": counts["research_article"],
        "selected_technical_documentation": counts["technical_documentation"],
        "textbook_storage_share_percent_estimated": round(composition_storage["textbooks"] / max(1, total_estimated_storage) * 100, 2),
        "research_article_storage_share_percent_estimated": round(composition_storage["research_articles"] / max(1, total_estimated_storage) * 100, 2),
        "technical_documentation_storage_share_percent_estimated": round(composition_storage["technical_documentation_and_reference"] / max(1, total_estimated_storage) * 100, 2),
        "other_research_storage_share_percent_estimated": round(composition_storage["other_research"] / max(1, total_estimated_storage) * 100, 2),
        "composition_targets_storage_percent": {"textbooks": 70, "research_articles": 20, "technical_documentation_and_reference": 10},
        "composition_target_status": "pilot; targets are goals and are not represented as achieved",
        "manual_overrides_file": str(OVERRIDES) if OVERRIDES.exists() else None,
        "full_text_downloads": 0,
    }
    validation = validate_manifest_records(master)
    quality = {
        "record_count": len(master),
        "with_title": sum(bool(row.get("title")) for row in master),
        "with_stable_identifier": sum(bool(stable_key(row)) or bool(row.get("publication_id")) for row in master),
        "with_category": sum(bool(row.get("classification", {}).get("primary_category")) for row in master),
        "with_selection_score": sum(row.get("metrics", {}).get("composite_score") is not None for row in master),
        "with_estimated_size": sum(row.get("access", {}).get("estimated_size_bytes") is not None for row in master),
        "with_actual_size": sum(row.get("access", {}).get("actual_size_bytes") is not None for row in master),
        "downloaded": sum(row.get("access", {}).get("download_status") == "downloaded" for row in master),
        "validation": validation,
        "type_counts_including_discovery": dict(Counter(str(row.get("resource_type")) for row in records)),
    }
    selection_summary["validation"] = validation
    selection_summary["metadata_quality"] = quality
    write_json(OUTPUT / "selection_summary.json", selection_summary)
    write_json(OUTPUT / "storage_estimates.json", storage)
    write_json(OUTPUT / "quality_report.json", quality)
    write_json(OUTPUT / "coverage_report.json", {
        "categories": {
            category["id"]: {
                "name": category["name"],
                "selected_count": sum(row.get("classification", {}).get("primary_category") == category["id"] for row in selected),
                "resource_type_counts": category_counts[category["id"]],
                "subtopic_counts": dict(Counter(subtopic for row in selected if row.get("classification", {}).get("primary_category") == category["id"] for subtopic in row.get("classification", {}).get("subtopics", []))),
            }
            for category in taxonomy["categories"]
        }
    })
    write_json(OUTPUT / "manifest_metadata.json", {
        "manifest_version": "final_v1",
        "generated_at": selection_summary["generated_at"],
        "snapshot_dates": {
            "openalex_pilot": (read_json(ARTICLE_ROOT / "summary.json") or {}).get("snapshot_date") if (ARTICLE_ROOT / "summary.json").is_file() else None,
            "textbooks": (read_json(BOOK_ROOT / "summary.json") or {}).get("generated_at") if (BOOK_ROOT / "summary.json").is_file() else None,
        },
        "master_selected_count": len(master),
        "master_jsonl": "master_catalog.jsonl",
        "full_text_downloads": 0,
        "manifest_schema": "research-library-publication-v1-plus-resource-type-and-book-metadata",
    })
    return {
        "manifest_version": "final_v1",
        "selected_count": len(master),
        "resource_type_counts": dict(counts),
        "category_counts": {key: sum(value.values()) for key, value in category_counts.items()},
        "estimated_total_bytes": storage["estimated_total_bytes"],
        "validation": validation,
    }


if __name__ == "__main__":
    print(json.dumps(generate(), indent=2, ensure_ascii=False))
