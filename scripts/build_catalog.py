from __future__ import annotations

from collections import Counter
import gzip
import json
import os
from pathlib import Path
import sqlite3
import sys
from typing import Any, Iterable

import duckdb
import pyarrow as pa

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATA_ROOT = Path(os.environ.get("LIBGEN_DATA_ROOT", ROOT / "data")).expanduser().resolve()
MANIFEST_ROOT = DATA_ROOT / "manifests" / "final_v1"
TEXTBOOK_ROOT = DATA_ROOT / "manifests" / "textbooks_v1"
ARTICLE_ROOT = DATA_ROOT / "manifests" / "pilot_v1"
CATALOG_DIR = DATA_ROOT / "catalog"
CATALOG_JSONL_PATH = CATALOG_DIR / "catalog.jsonl"
DUCKDB_PATH = CATALOG_DIR / "library.duckdb"
PARQUET_PATH = CATALOG_DIR / "catalog.parquet"  # Legacy derived cache; removed after a successful migration.
SUMMARY_PATH = CATALOG_DIR / "catalog_summary.json"
BATCH_SIZE = 3000


# This is a rebuildable query projection. Full publication records live only in catalog.jsonl.
SCHEMA = pa.schema([
    ("publication_id", pa.string()), ("record_offset", pa.int64()),
    ("title", pa.string()), ("authors", pa.string()), ("authors_text", pa.string()),
    ("publication_year", pa.int32()), ("publication_type", pa.string()), ("venue", pa.string()),
    ("category", pa.string()), ("category_name", pa.string()), ("subtopics", pa.string()),
    ("subjects_text", pa.string()), ("resource_type", pa.string()), ("education_levels", pa.string()),
    ("publisher", pa.string()), ("edition", pa.string()), ("formats_text", pa.string()),
    ("isbn", pa.string()), ("doi", pa.string()), ("openalex_id", pa.string()),
    ("canonical_work_id", pa.string()), ("page_count", pa.int32()), ("license", pa.string()),
    ("open_access", pa.bool_()), ("authorized_locations", pa.string()), ("metadata_sources", pa.string()),
    ("acquisition_status", pa.string()), ("selection_status", pa.string()), ("is_selected", pa.bool_()),
    ("priority_rank", pa.int32()), ("composite_score", pa.float64()), ("relevance_score", pa.float64()),
    ("citation_count", pa.int64()), ("estimated_size_bytes", pa.int64()), ("actual_size_bytes", pa.int64()),
    ("search_text", pa.string()),
])


def iter_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    if not path.exists():
        return
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Invalid JSON at {path}:{line_number}") from error


def json_text(value: Any) -> str:
    if value is None:
        return "[]"
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def load_overrides() -> dict[str, dict[str, Any]]:
    from src.selection.overrides import load_selection_overrides

    overrides, _ = load_selection_overrides(DATA_ROOT)
    return overrides


def make_catalog_row(record: dict[str, Any], category_names: dict[str, str], record_offset: int) -> dict[str, Any]:
    identifiers = record.get("identifiers") or {}
    classification = record.get("classification") or {}
    metrics = record.get("metrics") or {}
    access = record.get("access") or {}
    selection = record.get("selection") or {}
    book = record.get("book_metadata") or {}
    authors = record.get("authors") or []
    if not isinstance(authors, list):
        authors = [authors]
    subtopics = classification.get("subtopics") or []
    keywords = classification.get("keywords") or []
    source_subjects = book.get("source_subjects") or []
    subjects = [*keywords, *subtopics, *source_subjects]
    levels = book.get("educational_levels") or []
    formats = book.get("available_formats") or []
    sources = (record.get("provenance") or {}).get("metadata_sources") or []
    publisher = book.get("publisher") or ""
    if isinstance(publisher, list):
        publisher = "; ".join(str(item) for item in publisher if item)
    isbn = identifiers.get("isbn") or book.get("isbn13") or book.get("isbn10")
    status = selection.get("status") or ("selected" if selection.get("selected") else "discovered")
    title = str(record.get("title") or "")
    # Search projection deliberately omits abstracts and descriptions to avoid storing large duplicate text.
    search_parts = [title, " ".join(str(item) for item in authors), record.get("venue"),
                    " ".join(str(item) for item in subjects), isbn, identifiers.get("doi"),
                    " ".join(str(item) for item in levels), publisher,
                    classification.get("primary_category")]
    return {
        "publication_id": str(record.get("publication_id") or identifiers.get("openalex") or identifiers.get("doi") or isbn or ""),
        "record_offset": record_offset,
        "title": title,
        "authors": json_text(authors),
        "authors_text": "; ".join(str(item) for item in authors),
        "publication_year": record.get("publication_year"),
        "publication_type": str(record.get("publication_type") or record.get("document_type") or "unknown"),
        "venue": record.get("venue"),
        "category": classification.get("primary_category"),
        "category_name": category_names.get(str(classification.get("primary_category")), str(classification.get("primary_category") or "Unclassified")),
        "subtopics": json_text(subtopics),
        "subjects_text": "; ".join(str(item) for item in subjects if item),
        "resource_type": str(record.get("resource_type") or "other_research"),
        "education_levels": json_text(levels),
        "publisher": publisher,
        "edition": book.get("edition"),
        "formats_text": "; ".join(str(item.get("type") or "") for item in formats if isinstance(item, dict)),
        "isbn": isbn,
        "doi": identifiers.get("doi"),
        "openalex_id": identifiers.get("openalex"),
        "canonical_work_id": book.get("canonical_work_id"),
        "page_count": book.get("page_count"),
        "license": access.get("license"),
        "open_access": access.get("open_access"),
        "authorized_locations": json_text(access.get("authorized_locations") or []),
        "metadata_sources": json_text(sources),
        "acquisition_status": str(access.get("download_status") or "not_downloaded"),
        "selection_status": str(status),
        "is_selected": bool(selection.get("selected")),
        "priority_rank": selection.get("priority_rank"),
        "composite_score": metrics.get("composite_score"),
        "relevance_score": metrics.get("relevance_score"),
        "citation_count": metrics.get("citation_count"),
        "estimated_size_bytes": access.get("estimated_size_bytes"),
        "actual_size_bytes": access.get("actual_size_bytes"),
        "search_text": " ".join(str(item) for item in search_parts if item),
    }


def apply_overrides(record: dict[str, Any], overrides: dict[str, dict[str, Any]]) -> dict[str, Any]:
    override = overrides.get(str(record.get("publication_id")))
    if not override:
        return record
    row = dict(record)
    row["selection"] = dict(record.get("selection") or {})
    row["classification"] = dict(record.get("classification") or {})
    selection = row["selection"]
    selection["manual_override"] = True
    status = override.get("status")
    if status in {"discovered", "shortlisted", "selected", "excluded", "needs_review", "unavailable"}:
        selection["status"] = status
        selection["selected"] = status == "selected"
    elif "selected" in override:
        selection["selected"] = bool(override["selected"])
        selection["status"] = "selected" if override["selected"] else "excluded"
    if override.get("category"):
        row["classification"]["primary_category"] = override["category"]
    if isinstance(override.get("subtopics"), list):
        row["classification"]["subtopics"] = override["subtopics"]
    if override.get("priority") is not None:
        selection["priority_rank"] = int(override["priority"])
    if "reason" in override:
        if override.get("reason"):
            selection["reason"] = str(override["reason"])
        else:
            selection.pop("reason", None)
    return row


def index_schema_sql() -> str:
    type_names = {
        pa.string(): "VARCHAR", pa.int32(): "INTEGER", pa.int64(): "BIGINT",
        pa.float64(): "DOUBLE", pa.bool_(): "BOOLEAN",
    }
    columns = ", ".join(f'"{field.name}" {type_names[field.type]}' for field in SCHEMA)
    return f"CREATE TABLE catalog ({columns})"


def insert_index_batch(connection: duckdb.DuckDBPyConnection, batch: list[dict[str, Any]], *, first: bool) -> None:
    if not batch:
        return
    table = pa.Table.from_pylist(batch, schema=SCHEMA)
    connection.register("catalog_batch", table)
    try:
        if first:
            connection.execute("CREATE TABLE catalog AS SELECT * FROM catalog_batch")
        else:
            connection.execute("INSERT INTO catalog SELECT * FROM catalog_batch")
    finally:
        connection.unregister("catalog_batch")


def finish_index(connection: duckdb.DuckDBPyConnection, *, initialized: bool) -> None:
    if not initialized:
        connection.execute(index_schema_sql())
    for name, column in (("idx_catalog_publication_id", "publication_id"), ("idx_catalog_category", "category"),
                         ("idx_catalog_resource_type", "resource_type"), ("idx_catalog_selection_status", "selection_status")):
        connection.execute(f'CREATE INDEX IF NOT EXISTS {name} ON catalog ("{column}")')
    connection.execute("CHECKPOINT")


def build_search_index(catalog_path: Path = CATALOG_JSONL_PATH) -> dict[str, Any]:
    """Rebuild the optional DuckDB projection from the canonical JSONL file."""
    if not catalog_path.is_file():
        raise FileNotFoundError(f"Canonical JSONL catalog not found: {catalog_path}")
    taxonomy = json.loads((ROOT / "config" / "taxonomy.json").read_text(encoding="utf-8"))
    category_names = {item["id"]: item["name"] for item in taxonomy["categories"]}
    overrides = load_overrides()
    temporary = DUCKDB_PATH.with_suffix(".duckdb.tmp")
    temporary.unlink(missing_ok=True)
    connection = duckdb.connect(str(temporary))
    initialized = False
    batch: list[dict[str, Any]] = []
    count = 0
    try:
        with catalog_path.open("rb") as handle:
            while True:
                offset = handle.tell()
                line = handle.readline()
                if not line:
                    break
                if not line.strip():
                    continue
                record = json.loads(line)
                record = apply_overrides(record, overrides)
                batch.append(make_catalog_row(record, category_names, offset))
                count += 1
                if len(batch) >= BATCH_SIZE:
                    insert_index_batch(connection, batch, first=not initialized)
                    initialized = True
                    batch.clear()
        if batch:
            insert_index_batch(connection, batch, first=not initialized)
            initialized = True
        finish_index(connection, initialized=initialized)
    except Exception:
        connection.close()
        temporary.unlink(missing_ok=True)
        raise
    connection.close()
    temporary.replace(DUCKDB_PATH)
    return {"index": str(DUCKDB_PATH), "indexed_records": count, "index_bytes": DUCKDB_PATH.stat().st_size}


def generate_catalog() -> dict[str, Any]:
    taxonomy = json.loads((ROOT / "config" / "taxonomy.json").read_text(encoding="utf-8"))
    category_names = {item["id"]: item["name"] for item in taxonomy["categories"]}
    overrides = load_overrides()
    additions_path = CATALOG_DIR / "catalog_additions.jsonl"
    additions = {str(row.get("publication_id")): row for row in iter_jsonl(additions_path) if row.get("publication_id")}
    source_paths = [MANIFEST_ROOT / "master_catalog.jsonl", ARTICLE_ROOT / "discovery_candidates.jsonl", TEXTBOOK_ROOT / "discovery_candidates.jsonl"]
    catalog_temp = CATALOG_JSONL_PATH.with_suffix(".jsonl.tmp")
    index_temp = DUCKDB_PATH.with_suffix(".duckdb.tmp")
    seen_path = CATALOG_DIR / "catalog_seen.tmp.sqlite3"
    CATALOG_DIR.mkdir(parents=True, exist_ok=True)
    catalog_temp.unlink(missing_ok=True)
    index_temp.unlink(missing_ok=True)
    seen_path.unlink(missing_ok=True)

    seen = sqlite3.connect(seen_path)
    seen.execute("PRAGMA journal_mode=OFF")
    seen.execute("PRAGMA synchronous=OFF")
    seen.execute("CREATE TABLE seen (publication_id TEXT PRIMARY KEY)")
    connection = duckdb.connect(str(index_temp))
    initialized = False
    batch: list[dict[str, Any]] = []
    unique_count = selected_count = duplicate_count = input_count = 0
    counts_by_type: Counter[str] = Counter()
    counts_by_category: Counter[str] = Counter()
    try:
        with catalog_temp.open("wb") as output:
            for source_path in source_paths:
                for original in iter_jsonl(source_path):
                    input_count += 1
                    record = additions.get(str(original.get("publication_id")), original)
                    record = apply_overrides(record, overrides)
                    publication_id = str(record.get("publication_id") or "")
                    if not publication_id:
                        continue
                    inserted = seen.execute("INSERT OR IGNORE INTO seen VALUES (?)", [publication_id]).rowcount
                    if inserted == 0:
                        duplicate_count += 1
                        continue
                    if input_count % BATCH_SIZE == 0:
                        seen.commit()
                    line = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
                    record_offset = output.tell()
                    output.write(line)
                    row = make_catalog_row(record, category_names, record_offset)
                    batch.append(row)
                    unique_count += 1
                    selected_count += int(row["is_selected"])
                    counts_by_type[row["resource_type"]] += 1
                    counts_by_category[row["category"] or "unclassified"] += 1
                    if len(batch) >= BATCH_SIZE:
                        insert_index_batch(connection, batch, first=not initialized)
                        initialized = True
                        batch.clear()
            # Imported live-discovery records have no upstream snapshot row. Keep them
            # in their own small JSONL overlay and append them after source manifests.
            for publication_id, original in additions.items():
                if seen.execute("INSERT OR IGNORE INTO seen VALUES (?)", [publication_id]).rowcount == 0:
                    continue
                input_count += 1
                record = apply_overrides(original, overrides)
                line = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
                record_offset = output.tell()
                output.write(line)
                batch.append(make_catalog_row(record, category_names, record_offset))
                unique_count += 1
                selected_count += int(batch[-1]["is_selected"])
                counts_by_type[batch[-1]["resource_type"]] += 1
                counts_by_category[batch[-1]["category"] or "unclassified"] += 1
                if len(batch) >= BATCH_SIZE:
                    insert_index_batch(connection, batch, first=not initialized)
                    initialized = True
                    batch.clear()
            output.flush()
            os.fsync(output.fileno())
        seen.commit()
        if batch:
            insert_index_batch(connection, batch, first=not initialized)
            initialized = True
            batch.clear()
        finish_index(connection, initialized=initialized)
    except Exception:
        connection.close()
        seen.close()
        catalog_temp.unlink(missing_ok=True)
        index_temp.unlink(missing_ok=True)
        seen_path.unlink(missing_ok=True)
        raise
    connection.close()
    seen.close()
    catalog_temp.replace(CATALOG_JSONL_PATH)
    index_temp.replace(DUCKDB_PATH)
    seen_path.unlink(missing_ok=True)
    # The Parquet copy duplicated the normalized catalog and is no longer needed.
    PARQUET_PATH.unlink(missing_ok=True)

    summary = {
        "catalog_jsonl": str(CATALOG_JSONL_PATH),
        "catalog_jsonl_bytes": CATALOG_JSONL_PATH.stat().st_size,
        "query_index": str(DUCKDB_PATH),
        "query_index_bytes": DUCKDB_PATH.stat().st_size,
        "record_count": unique_count,
        "selected_count": selected_count,
        "candidate_count": unique_count - selected_count,
        "records_by_resource_type": dict(counts_by_type),
        "records_by_category": dict(counts_by_category),
        "input_records_seen": input_count,
        "duplicate_input_records_removed": duplicate_count,
        "full_text_downloads": 0,
        "embeddings_generated": 0,
    }
    SUMMARY_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(generate_catalog(), ensure_ascii=False, indent=2))
