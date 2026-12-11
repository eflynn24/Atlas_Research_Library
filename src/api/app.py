from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any

import duckdb
import yaml
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_ROOT = PROJECT_ROOT / "frontend"
DATA_ROOT = Path(os.environ.get("LIBGEN_DATA_ROOT", PROJECT_ROOT / "data")).expanduser().resolve()
CATALOG_JSONL = DATA_ROOT / "catalog" / "catalog.jsonl"
CATALOG_DB = DATA_ROOT / "catalog" / "library.duckdb"  # Optional, rebuildable query projection.
MANIFEST_ROOT = DATA_ROOT / "manifests" / "final_v1"
OVERRIDES_FILE = DATA_ROOT / "checkpoints" / "selection_decisions.jsonl"
LEGACY_OVERRIDES_FILE = DATA_ROOT / "checkpoints" / "selection_overrides.json"
READING_LIST_FILE = DATA_ROOT / "checkpoints" / "reading_list.json"
SORT_COLUMNS = {
    "title": "title", "year": "publication_year", "score": "composite_score",
    "citations": "citation_count", "priority": "priority_rank", "category": "category_name",
}
SELECTION_STATUSES = {"discovered", "shortlisted", "selected", "excluded", "needs_review", "unavailable"}
_INDEX_BUILD_LOCK = threading.Lock()
_OVERRIDE_CACHE_LOCK = threading.Lock()
_INDEX_DECISION_SIGNATURE: tuple[int, int] | None = None
_OVERRIDE_CACHE_SIGNATURE: tuple[tuple[int, int], ...] | None = None
_OVERRIDE_CACHE: dict[str, dict[str, Any]] = {}
_OVERRIDE_CACHE_UPDATED_AT: str | None = None


def selection_overrides(*, refresh: bool = False) -> tuple[dict[str, dict[str, Any]], str | None]:
    global _OVERRIDE_CACHE_SIGNATURE, _OVERRIDE_CACHE, _OVERRIDE_CACHE_UPDATED_AT
    paths = (OVERRIDES_FILE, LEGACY_OVERRIDES_FILE)
    signature = tuple(
        (path.stat().st_mtime_ns, path.stat().st_size) if path.is_file() else (0, 0)
        for path in paths
    )
    with _OVERRIDE_CACHE_LOCK:
        if refresh or signature != _OVERRIDE_CACHE_SIGNATURE:
            from src.selection.overrides import load_selection_overrides

            _OVERRIDE_CACHE, _OVERRIDE_CACHE_UPDATED_AT = load_selection_overrides(DATA_ROOT)
            _OVERRIDE_CACHE_SIGNATURE = signature
        return _OVERRIDE_CACHE, _OVERRIDE_CACHE_UPDATED_AT


def apply_selection_override(record: dict[str, Any]) -> dict[str, Any]:
    override = selection_overrides()[0].get(str(record.get("publication_id")))
    if not override:
        return record
    row = dict(record)
    row["selection"] = dict(record.get("selection") or {})
    row["classification"] = dict(record.get("classification") or {})
    selection = row["selection"]
    selection["manual_override"] = True
    status = override.get("status")
    if status in SELECTION_STATUSES:
        selection["status"] = status
        selection["selected"] = status == "selected"
    elif "selected" in override:
        selection["selected"] = bool(override["selected"])
        selection["status"] = "selected" if override["selected"] else "excluded"
    if override.get("priority") is not None:
        selection["priority_rank"] = int(override["priority"])
    if "reason" in override:
        if override.get("reason"):
            selection["reason"] = str(override["reason"])
        else:
            selection.pop("reason", None)
    if override.get("category"):
        row["classification"]["primary_category"] = override["category"]
    if isinstance(override.get("subtopics"), list):
        row["classification"]["subtopics"] = [str(item) for item in override["subtopics"] if str(item)]
    return row


def decision_log_signature() -> tuple[int, int]:
    try:
        stat = OVERRIDES_FILE.stat()
        return stat.st_mtime_ns, stat.st_size
    except OSError:
        return 0, 0


def search_index_is_stale() -> bool:
    global _INDEX_DECISION_SIGNATURE
    if not CATALOG_DB.is_file():
        return True
    try:
        check = duckdb.connect(str(CATALOG_DB), read_only=True)
        columns = {str(row[1]) for row in check.execute("PRAGMA table_info('catalog')").fetchall()}
        check.close()
        if "record_offset" not in columns:
            return True
        database_mtime = CATALOG_DB.stat().st_mtime_ns
        base_mtimes = [path.stat().st_mtime_ns for path in (CATALOG_JSONL, LEGACY_OVERRIDES_FILE) if path.is_file()]
        if database_mtime < max(base_mtimes or [0]):
            return True
        current_signature = decision_log_signature()
        if _INDEX_DECISION_SIGNATURE is None:
            if OVERRIDES_FILE.is_file() and database_mtime < OVERRIDES_FILE.stat().st_mtime_ns:
                return True
            _INDEX_DECISION_SIGNATURE = current_signature
            return False
        return current_signature != _INDEX_DECISION_SIGNATURE
    except duckdb.Error:
        return True


def ensure_search_index() -> None:
    global _INDEX_DECISION_SIGNATURE
    if not search_index_is_stale():
        return
    with _INDEX_BUILD_LOCK:
        if not search_index_is_stale():
            return
        try:
            from scripts.build_catalog import build_search_index, generate_catalog

            if not CATALOG_JSONL.is_file():
                generate_catalog()
            else:
                build_search_index(CATALOG_JSONL)
            _INDEX_DECISION_SIGNATURE = decision_log_signature()
        except Exception as error:
            raise HTTPException(status_code=503, detail=f"Catalog query index could not be rebuilt from JSONL: {error}") from error


def get_connection(read_only: bool = True) -> duckdb.DuckDBPyConnection:
    ensure_search_index()
    try:
        return duckdb.connect(str(CATALOG_DB), read_only=read_only)
    except duckdb.Error as error:
        raise HTTPException(status_code=503, detail=f"Catalog database unavailable: {error}") from error


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def taxonomy_minimal() -> dict[str, Any]:
    value = read_json(PROJECT_ROOT / "config" / "taxonomy.json", {"categories": []})
    storage_limits = yaml.safe_load((PROJECT_ROOT / "config" / "storage_limits.yaml").read_text(encoding="utf-8")) or {}
    total_storage_tb = float(storage_limits.get("total_tb", 7.5))
    configured_quotas = storage_limits.get("quotas_tb", {})
    reserve_name = "Metadata, Search Indexes & Reserve"
    category_quota_total = sum(float(quota or 0) for name, quota in configured_quotas.items() if name != reserve_name)
    reserve_quota_tb = float(configured_quotas.get(reserve_name, max(0.0, total_storage_tb - category_quota_total)))
    return {
        "total_storage_tb": total_storage_tb,
        "storage_reserve_tb": reserve_quota_tb,
        "categories": [
            {
                "id": category["id"], "name": category["name"],
                "storage_quota_tb": category.get("storage_quota_tb"),
                "pilot_target_publications": category.get("pilot_target_publications"),
                "final_target_publications": category.get("final_target_publications"),
                "batch_targets": category.get("batch_targets", []),
                "subtopics": [subtopic.get("name") for subtopic in category.get("subtopics", [])],
                "openalex_fields": category.get("openalex_fields", []),
            }
            for category in value.get("categories", [])
        ]
    }


def build_where(*, q: str | None, category: str | None, resource_type: str | None,
                status: str | None, selected_only: bool | None, year_from: int | None,
                year_to: int | None, topic: str | None, education_level: str | None,
                publisher: str | None, open_access: bool | None, edition: str | None = None,
                document_format: str | None = None, acquisition_status: str | None = None,
                priority_limit: int | None = None, publication_type: str | None = None,
                min_citations: int | None = None) -> tuple[str, list[Any]]:
    conditions: list[str] = []
    params: list[Any] = []
    if q:
        conditions.append("search_text ILIKE ?")
        params.append(f"%{q.strip()}%")
    if category:
        conditions.append("category = ?")
        params.append(category)
    if resource_type:
        if resource_type == "reference_book":
            conditions.append("resource_type IN ('research_book_candidate','book_record','reference_book','reference_entry')")
        else:
            conditions.append("resource_type = ?")
            params.append(resource_type)
    if status:
        conditions.append("selection_status = ?")
        params.append(status)
    if selected_only is True:
        conditions.append("is_selected = TRUE")
    elif selected_only is False:
        conditions.append("is_selected = FALSE")
    if year_from is not None:
        conditions.append("publication_year >= ?")
        params.append(year_from)
    if year_to is not None:
        conditions.append("publication_year <= ?")
        params.append(year_to)
    if topic:
        # Topic filters should reflect explicit title/subject classification, not
        # incidental mentions in abstracts or descriptions. General `q` search
        # still searches the complete catalog text.
        conditions.append("(subtopics ILIKE ? OR subjects_text ILIKE ? OR title ILIKE ?)")
        params.extend((f"%{topic}%", f"%{topic}%", f"%{topic}%"))
    if education_level:
        if education_level == "level_unspecified":
            conditions.append("education_levels = '[]'")
        else:
            conditions.append("education_levels ILIKE ?")
            params.append(f"%{education_level}%")
    if publisher:
        conditions.append("publisher ILIKE ?")
        params.append(f"%{publisher}%")
    if open_access is not None:
        conditions.append("open_access = ?")
        params.append(open_access)
    if edition:
        conditions.append("edition ILIKE ?")
        params.append(f"%{edition}%")
    if document_format:
        conditions.append("formats_text ILIKE ?")
        params.append(f"%{document_format}%")
    if acquisition_status:
        conditions.append("acquisition_status = ?")
        params.append(acquisition_status)
    if priority_limit is not None:
        conditions.append("priority_rank <= ?")
        params.append(priority_limit)
    if publication_type:
        conditions.append("publication_type = ?")
        params.append(publication_type)
    if min_citations is not None:
        conditions.append("citation_count >= ?")
        params.append(min_citations)
    return (" WHERE " + " AND ".join(conditions)) if conditions else "", params


def rows_to_records(rows: list[tuple[Any, ...]]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with CATALOG_JSONL.open("rb") as handle:
        for row in rows:
            try:
                handle.seek(int(row[0]))
                value = json.loads(handle.readline())
                records.append(apply_selection_override(value))
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
    return records


def read_catalog_record(record_offset: int) -> dict[str, Any]:
    with CATALOG_JSONL.open("rb") as handle:
        handle.seek(record_offset)
        return json.loads(handle.readline())


app = FastAPI(title="Research Library", version="0.2.0")
app.mount("/assets", StaticFiles(directory=FRONTEND_ROOT), name="assets")


@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    return FileResponse(FRONTEND_ROOT / "index.html", media_type="text/html")


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok" if CATALOG_JSONL.exists() else "catalog_not_built",
        "catalog_jsonl": str(CATALOG_JSONL),
        "query_index": str(CATALOG_DB) if CATALOG_DB.exists() else None,
        "query_index_rebuildable": True,
        "data_root": str(DATA_ROOT),
    }


@app.get("/api/taxonomy")
def taxonomy() -> dict[str, Any]:
    return taxonomy_minimal()


@app.get("/api/catalog/search")
def catalog_search(
    q: str | None = None,
    category: str | None = None,
    resource_type: str | None = None,
    status: str | None = None,
    selected_only: bool | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    topic: str | None = None,
    education_level: str | None = None,
    publisher: str | None = None,
    open_access: bool | None = None,
    edition: str | None = None,
    document_format: str | None = None,
    acquisition_status: str | None = None,
    priority_limit: int | None = Query(None, ge=1),
    publication_type: str | None = None,
    min_citations: int | None = Query(None, ge=0),
    page: int = Query(1, ge=1),
    page_size: int = Query(24, ge=1, le=100),
    sort: str = "score",
    order: str = "desc",
) -> dict[str, Any]:
    where, params = build_where(q=q, category=category, resource_type=resource_type, status=status,
                                selected_only=selected_only, year_from=year_from, year_to=year_to,
                                topic=topic, education_level=education_level, publisher=publisher,
                                open_access=open_access, edition=edition, document_format=document_format,
                                acquisition_status=acquisition_status, priority_limit=priority_limit,
                                publication_type=publication_type, min_citations=min_citations)
    sort_column = SORT_COLUMNS.get(sort, "composite_score")
    direction = "ASC" if order.casefold() == "asc" else "DESC"
    connection = get_connection()
    try:
        total = connection.execute(f"SELECT COUNT(*) FROM catalog{where}", params).fetchone()[0]
        selected_count = connection.execute(f"SELECT COUNT(*) FROM catalog{where}{' AND ' if where else ' WHERE '}is_selected = TRUE", params).fetchone()[0]
        offset = (page - 1) * page_size
        rows = connection.execute(
            f"SELECT record_offset FROM catalog{where} ORDER BY {sort_column} {direction} NULLS LAST, title ASC LIMIT ? OFFSET ?",
            [*params, page_size, offset],
        ).fetchall()
    finally:
        connection.close()
    return {
        "items": rows_to_records(rows), "page": page, "page_size": page_size,
        "total": total, "selected_count": selected_count,
        "pages": (total + page_size - 1) // page_size,
    }


@app.get("/api/catalog/facets")
def catalog_facets(category: str, topic: str | None = None) -> dict[str, Any]:
    where, params = build_where(
        q=None, category=category, resource_type=None, status=None, selected_only=True,
        year_from=None, year_to=None, topic=topic, education_level=None, publisher=None,
        open_access=None,
    )
    connection = get_connection()
    try:
        rows = connection.execute(f"SELECT resource_type, education_levels FROM catalog{where}", params).fetchall()
    finally:
        connection.close()
    resource_counts: Counter[str] = Counter()
    level_counts: Counter[str] = Counter()
    for resource_type, serialized_levels in rows:
        resource_counts[str(resource_type)] += 1
        if resource_type == "textbook":
            try:
                levels = json.loads(serialized_levels or "[]")
            except (TypeError, json.JSONDecodeError):
                levels = []
            for level in levels:
                level_counts[str(level)] += 1
    reference_count = sum(resource_counts[key] for key in ("research_book_candidate", "book_record", "reference_book", "reference_entry"))
    return {
        "category": category, "topic": topic, "total": len(rows),
        "resource_counts": dict(resource_counts),
        "textbook_levels": dict(level_counts),
        "reference_book_count": reference_count,
        "research_article_count": resource_counts.get("research_article", 0),
    }


@app.get("/api/catalog/record/{publication_id:path}")
def catalog_record(publication_id: str) -> dict[str, Any]:
    connection = get_connection()
    try:
        row = connection.execute("SELECT record_offset FROM catalog WHERE publication_id = ? LIMIT 1", [publication_id]).fetchone()
    finally:
        connection.close()
    if not row:
        raise HTTPException(status_code=404, detail="Catalog record not found")
    return rows_to_records([(row[0],)])[0]


@app.get("/api/catalog/stats")
def catalog_stats() -> dict[str, Any]:
    connection = get_connection()
    try:
        total, selected, estimated = connection.execute(
            "SELECT COUNT(*), COUNT(*) FILTER (WHERE is_selected), COALESCE(SUM(estimated_size_bytes) FILTER (WHERE is_selected), 0) FROM catalog"
        ).fetchone()
        type_rows = connection.execute("SELECT resource_type, COUNT(*) total, COUNT(*) FILTER (WHERE is_selected) selected FROM catalog GROUP BY 1 ORDER BY 1").fetchall()
        category_rows = connection.execute("SELECT category, category_name, COUNT(*) total, COUNT(*) FILTER (WHERE is_selected) selected FROM catalog GROUP BY 1,2 ORDER BY 2").fetchall()
        status_rows = connection.execute("SELECT selection_status, COUNT(*) FROM catalog GROUP BY 1 ORDER BY 1").fetchall()
        availability = connection.execute("SELECT COUNT(*) FILTER (WHERE open_access IS TRUE OR authorized_locations <> '[]'), COUNT(*) FILTER (WHERE acquisition_status = 'downloaded') FROM catalog WHERE is_selected").fetchone()
        isbn_count = connection.execute("SELECT COUNT(DISTINCT isbn) FROM catalog WHERE isbn IS NOT NULL AND is_selected AND resource_type IN ('textbook','book_record','research_book_candidate','reference_entry')").fetchone()[0]
        author_rows = connection.execute("SELECT authors FROM catalog WHERE is_selected").fetchall()
        publisher_rows = connection.execute("SELECT publisher FROM catalog WHERE is_selected AND publisher IS NOT NULL").fetchall()
    finally:
        connection.close()
    authors: set[str] = set()
    for (serialized,) in author_rows:
        try:
            authors.update(str(item) for item in json.loads(serialized) if item)
        except (TypeError, json.JSONDecodeError):
            pass
    publishers = {item.strip() for (serialized,) in publisher_rows for item in str(serialized).split(";") if item.strip()}
    catalog_summary = read_json(DATA_ROOT / "catalog" / "catalog_summary.json", {})
    return {
        "catalog_records": total,
        "selected_records": selected,
        "discovery_records": total - selected,
        "unique_authors": len(authors),
        "unique_publishers": len(publishers),
        "unique_isbns": isbn_count,
        "duplicate_records_removed": catalog_summary.get("duplicate_input_records_removed", 0),
        "resource_types": [{"resource_type": kind, "total": count, "selected": chosen} for kind, count, chosen in type_rows],
        "categories": [{"id": category, "name": name, "total": count, "selected": chosen} for category, name, count, chosen in category_rows],
        "selection_statuses": dict(status_rows),
        "authorized_availability_count": availability[0],
        "downloaded_count": availability[1],
        "estimated_selected_storage_bytes": estimated,
        "actual_document_bytes": 0,
        "full_text_downloads": 0,
    }


@app.get("/api/catalog/selection-summary")
def selection_summary() -> dict[str, Any]:
    """Small, server-side aggregates for the selection workspace; never fetch catalog rows."""
    connection = get_connection()
    try:
        total, selected, selected_bytes, available, downloaded = connection.execute(
            "SELECT COUNT(*), COUNT(*) FILTER (WHERE is_selected), "
            "COALESCE(SUM(estimated_size_bytes) FILTER (WHERE is_selected), 0), "
            "COUNT(*) FILTER (WHERE is_selected AND (open_access IS TRUE OR authorized_locations <> '[]')), "
            "COUNT(*) FILTER (WHERE acquisition_status = 'downloaded') FROM catalog"
        ).fetchone()
        status_rows = connection.execute(
            "SELECT COALESCE(selection_status, 'discovered'), COUNT(*), "
            "COALESCE(SUM(estimated_size_bytes), 0) FROM catalog GROUP BY 1 ORDER BY 1"
        ).fetchall()
        type_rows = connection.execute(
            "SELECT resource_type, COUNT(*), COUNT(*) FILTER (WHERE is_selected), "
            "COUNT(*) FILTER (WHERE selection_status = 'shortlisted'), "
            "COALESCE(SUM(estimated_size_bytes) FILTER (WHERE is_selected), 0) "
            "FROM catalog GROUP BY 1 ORDER BY 1"
        ).fetchall()
        category_rows = connection.execute(
            "SELECT category, category_name, COUNT(*), COUNT(*) FILTER (WHERE is_selected), "
            "COALESCE(SUM(estimated_size_bytes) FILTER (WHERE is_selected), 0) "
            "FROM catalog GROUP BY 1,2 ORDER BY 2"
        ).fetchall()
    finally:
        connection.close()

    _, override_updated = selection_overrides()
    manifest_data = read_json(MANIFEST_ROOT / "manifest_metadata.json", {}) or {}
    generated_at = manifest_data.get("generated_at")
    stale = False
    if override_updated:
        try:
            override_time = datetime.fromisoformat(str(override_updated).replace("Z", "+00:00"))
            manifest_time = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00")) if generated_at else None
            stale = manifest_time is None or override_time > manifest_time
        except ValueError:
            stale = True
    statuses = {str(status): {"count": count, "estimated_size_bytes": size} for status, count, size in status_rows}
    return {
        "catalog_records": total,
        "selected_records": selected,
        "selected_estimated_size_bytes": selected_bytes,
        "authorized_selected_records": available,
        "downloaded_records": downloaded,
        "statuses": statuses,
        "resource_types": [
            {"resource_type": kind, "total": count, "selected": chosen, "shortlisted": shortlisted,
             "selected_estimated_size_bytes": size}
            for kind, count, chosen, shortlisted, size in type_rows
        ],
        "categories": [
            {"id": category, "name": name, "total": count, "selected": chosen,
             "selected_estimated_size_bytes": size}
            for category, name, count, chosen, size in category_rows
        ],
        "manifest_stale": stale,
        "manifest_generated_at": generated_at,
        "last_manual_update_at": override_updated,
    }


@app.get("/api/progress")
def collection_progress() -> dict[str, Any]:
    taxonomy_value = taxonomy_minimal()
    connection = get_connection()
    try:
        rows = connection.execute(
            "SELECT category, resource_type, COUNT(*) total, COUNT(*) FILTER (WHERE is_selected) selected FROM catalog GROUP BY 1,2"
        ).fetchall()
    finally:
        connection.close()
    counts: dict[str, dict[str, dict[str, int]]] = {}
    for category, resource_type, total, selected in rows:
        counts.setdefault(category or "unclassified", {})[resource_type] = {"total": total, "selected": selected}
    category_rows = []
    for category in taxonomy_value["categories"]:
        values = counts.get(category["id"], {})
        selected_count = sum(value["selected"] for value in values.values())
        category_rows.append({
            "id": category["id"], "name": category["name"],
            "selected": selected_count,
            "discovered": sum(value["total"] for value in values.values()),
            "pilot_target": category.get("pilot_target_publications", 1000),
            "final_target": category.get("final_target_publications"),
            "batch_targets": category.get("batch_targets", []),
            "by_resource_type": values,
        })
    total_selected = sum(row["selected"] for row in category_rows)
    stage_count = max((len(category.get("batch_targets", [])) for category in taxonomy_value["categories"]), default=0)
    stage_totals = [sum(category.get("batch_targets", [])[index] for category in taxonomy_value["categories"] if len(category.get("batch_targets", [])) > index) for index in range(stage_count)]
    return {
        "selected_count": total_selected,
        "batch_targets_total": stage_totals,
        "current_batch": next((target for target in stage_totals if total_selected < target), stage_totals[-1] if stage_totals else 0),
        "categories": category_rows,
    }


@app.get("/api/sources")
def sources() -> dict[str, Any]:
    source_config = yaml.safe_load((PROJECT_ROOT / "config" / "sources.yaml").read_text(encoding="utf-8")) or {}
    standard = {
        "openalex": "OpenAlex", "open_textbook_library": "Open Textbook Library", "open_library": "Open Library",
        "semantic_scholar": "Semantic Scholar", "arxiv": "arXiv", "dblp": "DBLP", "crossref": "Crossref",
        "pubmed": "PubMed", "unpaywall": "Unpaywall", "doab": "DOAB", "oapen": "OAPEN",
        "openstax": "OpenStax", "bc_campus": "BCcampus", "google_books": "Google Books",
    }
    connection = get_connection()
    try:
        source_field = connection.execute("SELECT metadata_sources, COUNT(*) FROM catalog GROUP BY 1").fetchall()
    finally:
        connection.close()
    counts: Counter[str] = Counter()
    for serialized, count in source_field:
        try:
            for source in json.loads(serialized):
                counts[str(source)] += count
        except (TypeError, json.JSONDecodeError):
            continue
    rows = []
    for key, name in standard.items():
        cfg = source_config.get(key, {})
        configured = key in source_config or key in ("open_textbook_library", "open_library")
        rows.append({
            "id": key, "name": name, "record_count": counts.get(key, 0),
            "status": "ingested" if counts.get(key, 0) else "configured" if configured else "planned",
            "rate_per_second": cfg.get("rate_per_second"),
            "credential_environment_variable": cfg.get("api_key_env") or cfg.get("mailto_env") or cfg.get("email_env"),
            "full_text_acquired": False,
        })
    checkpoint_root = DATA_ROOT / "checkpoints"
    from src.selection.overrides import iter_decision_events

    return {
        "sources": rows,
        "raw_checkpoints": len(list(checkpoint_root.glob("*.json"))) + len(list(checkpoint_root.glob("*.jsonl"))),
        "selection_decisions": sum(1 for _ in iter_decision_events(OVERRIDES_FILE)),
    }


@app.get("/api/storage")
def storage() -> dict[str, Any]:
    estimates = read_json(MANIFEST_ROOT / "storage_estimates.json", {})
    estimates["actual_document_bytes"] = 0
    estimates["documents_downloaded"] = 0
    actual_types = estimates.get("planning_estimates_by_resource_type_bytes", {})
    composition = estimates.get("estimated_composition_bytes", {})
    estimates["actual_resource_type_estimates_bytes"] = actual_types
    estimates["planning_estimates_by_resource_type_bytes"] = {
        "textbook": composition.get("textbooks", 0),
        "research_article": composition.get("research_articles", 0),
        "technical_documentation": composition.get("technical_documentation_and_reference", 0),
        "other_research": composition.get("other_research", 0),
    }
    return estimates


@app.post("/api/storage/estimate")
def set_storage_estimate(payload: dict[str, Any]) -> dict[str, Any]:
    global _INDEX_DECISION_SIGNATURE
    try:
        article_size_mb = int(payload.get("article_size_mb"))
    except (TypeError, ValueError) as error:
        raise HTTPException(status_code=400, detail="article_size_mb must be 2, 3, or 5") from error
    if article_size_mb not in (2, 3, 5):
        raise HTTPException(status_code=400, detail="article_size_mb must be 2, 3, or 5")
    settings_path = DATA_ROOT / "checkpoints" / "storage_estimate_settings.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    value = {"article_size_bytes": article_size_mb * 1_000_000, "article_size_mb": article_size_mb,
             "updated_at": datetime.now(timezone.utc).isoformat(), "source": "storage-management-ui"}
    temporary = settings_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    temporary.replace(settings_path)
    try:
        from scripts.build_final_manifests import generate
        from scripts.build_catalog import generate_catalog
        manifests = generate()
        catalog = generate_catalog()
        _INDEX_DECISION_SIGNATURE = decision_log_signature()
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Could not regenerate storage estimates: {error}") from error
    return {"settings": value, "manifests": manifests, "catalog": catalog}


@app.get("/api/manifests")
def manifests() -> dict[str, Any]:
    names = [
        "master_catalog.jsonl", "master_catalog.json", "master_identifiers.json",
        "textbooks.jsonl", "textbooks.json", "research_articles.jsonl", "research_articles.json",
        "technical_documentation.jsonl", "technical_documentation.json", "reference_books.json",
        "priority_textbooks.json", "textbook_editions.json", "selection_summary.json",
        "storage_estimates.json", "coverage_report.json", "quality_report.json",
    ]
    return {"manifests": [{"name": name, "exists": (MANIFEST_ROOT / name).is_file(), "bytes": (MANIFEST_ROOT / name).stat().st_size if (MANIFEST_ROOT / name).is_file() else 0, "url": f"/api/manifests/file/{name}"} for name in names]}


@app.get("/api/manifests/file/{name}")
def manifest_file(name: str) -> FileResponse:
    if "/" in name or "\\" in name or name.startswith("."):
        raise HTTPException(status_code=400, detail="Invalid manifest name")
    path = (MANIFEST_ROOT / name).resolve()
    if not path.is_relative_to(MANIFEST_ROOT.resolve()) or not path.is_file():
        raise HTTPException(status_code=404, detail="Manifest not found")
    return FileResponse(path, filename=name)


@app.get("/api/reading-list")
def reading_list(
    page: int = Query(1, ge=1),
    page_size: int = Query(24, ge=1, le=100),
    q: str | None = None,
) -> dict[str, Any]:
    """Return saved catalog records without loading the full catalog into the client."""
    saved = read_json(READING_LIST_FILE, {"schema_version": "reading-list-v1", "records": []})
    entries = saved.get("records", []) if isinstance(saved, dict) else []
    entries = [entry for entry in entries if isinstance(entry, dict) and entry.get("publication_id")]
    start = (page - 1) * page_size
    page_entries = entries
    if not page_entries:
        return {"items": [], "page": page, "page_size": page_size, "total": 0, "pages": 0}
    values_sql = ", ".join("(?, ?)" for _ in page_entries)
    values_params: list[Any] = []
    for rank, entry in enumerate(page_entries):
        values_params.extend((str(entry["publication_id"]), rank))
    where_q = " AND c.search_text ILIKE ?" if q else ""
    if q:
        values_params.append(f"%{q.strip()}%")
    connection = get_connection()
    try:
        rows = connection.execute(
            f"SELECT c.record_offset FROM catalog c JOIN (VALUES {values_sql}) AS saved(publication_id, saved_rank) "
            f"ON c.publication_id = saved.publication_id{where_q} ORDER BY saved.saved_rank DESC LIMIT ? OFFSET ?",
            [*values_params, page_size, start],
        ).fetchall()
    finally:
        connection.close()
    records = rows_to_records(rows)
    all_ids = [str(entry["publication_id"]) for entry in entries]
    if all_ids:
        count_filter = "publication_id IN (SELECT UNNEST(?))"
        count_params: list[Any] = [all_ids]
        if q:
            count_filter += " AND search_text ILIKE ?"
            count_params.append(f"%{q.strip()}%")
        connection = get_connection()
        try:
            total = int(connection.execute(f"SELECT COUNT(*) FROM catalog WHERE {count_filter}", count_params).fetchone()[0])
        finally:
            connection.close()
    else:
        total = 0
    return {"items": records, "page": page, "page_size": page_size, "total": total, "pages": (total + page_size - 1) // page_size}


@app.get("/api/reading-list/ids")
def reading_list_ids() -> dict[str, Any]:
    saved = read_json(READING_LIST_FILE, {"schema_version": "reading-list-v1", "records": []})
    entries = saved.get("records", []) if isinstance(saved, dict) else []
    identifiers = list(dict.fromkeys(str(entry["publication_id"]) for entry in entries if isinstance(entry, dict) and entry.get("publication_id")))
    return {"count": len(identifiers), "publication_ids": identifiers}


@app.post("/api/reading-list")
def update_reading_list(payload: dict[str, Any]) -> dict[str, Any]:
    publication_id = str(payload.get("publication_id") or "")
    should_save = bool(payload.get("saved"))
    if not publication_id:
        raise HTTPException(status_code=400, detail="publication_id is required")
    connection = get_connection()
    try:
        exists = connection.execute("SELECT 1 FROM catalog WHERE publication_id = ? LIMIT 1", [publication_id]).fetchone()
    finally:
        connection.close()
    if not exists:
        raise HTTPException(status_code=404, detail="Catalog record not found")
    saved = read_json(READING_LIST_FILE, {"schema_version": "reading-list-v1", "records": []})
    entries = saved.get("records", []) if isinstance(saved, dict) else []
    entries = [entry for entry in entries if isinstance(entry, dict) and entry.get("publication_id")]
    entries = [entry for entry in entries if str(entry["publication_id"]) != publication_id]
    if should_save:
        entries.append({"publication_id": publication_id, "saved_at": datetime.now(timezone.utc).isoformat()})
    READING_LIST_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = READING_LIST_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps({"schema_version": "reading-list-v1", "records": entries}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(READING_LIST_FILE)
    return {"saved": should_save, "count": len(entries), "publication_id": publication_id}


@app.post("/api/selection/override")
def save_selection_override(payload: dict[str, Any]) -> dict[str, Any]:
    decisions = payload.get("decisions") if isinstance(payload.get("decisions"), list) else [payload]
    if not decisions or len(decisions) > 500:
        raise HTTPException(status_code=400, detail="Submit 1–500 selection decisions")
    if any(not isinstance(item, dict) for item in decisions):
        raise HTTPException(status_code=400, detail="Each selection decision must be a JSON object")
    identifiers = list(dict.fromkeys(str(item.get("publication_id") or "") for item in decisions))
    identifiers = [identifier for identifier in identifiers if identifier]
    if not identifiers:
        raise HTTPException(status_code=400, detail="Each decision requires a publication_id")
    placeholders = ", ".join("?" for _ in identifiers)
    # This request already verified the index before appending. Keep the JSONL
    # decision log and its query projection in sync without triggering a full
    # index rebuild for each UI edit.
    connection = duckdb.connect(str(CATALOG_DB), read_only=False)
    try:
        catalog_rows = connection.execute(
            f"SELECT publication_id, record_offset, category FROM catalog WHERE publication_id IN ({placeholders})",
            identifiers,
        ).fetchall()
    finally:
        connection.close()
    catalog_by_id = {str(row[0]): (int(row[1]), str(row[2] or "")) for row in catalog_rows}
    taxonomy_value = read_json(PROJECT_ROOT / "config" / "taxonomy.json", {"categories": []})
    allowed_categories = {item["id"]: item for item in taxonomy_value.get("categories", [])}
    updated_at = datetime.now(timezone.utc).isoformat()
    events: list[dict[str, Any]] = []
    for decision in decisions:
        publication_id = str(decision.get("publication_id") or "")
        current = catalog_by_id.get(publication_id)
        if not current:
            continue
        category_choice = decision.get("category")
        if category_choice is not None and (not isinstance(category_choice, str) or category_choice not in allowed_categories):
            raise HTTPException(status_code=400, detail=f"Unknown category: {category_choice}")
        status = decision.get("status")
        if status is None and "selected" in decision:
            status = "selected" if bool(decision["selected"]) else "excluded"
        if status is not None and (not isinstance(status, str) or status not in SELECTION_STATUSES):
            raise HTTPException(status_code=400, detail=f"Unknown selection status: {status}")
        target_category = category_choice or current[1]
        if "subtopics" in decision:
            subtopics = decision["subtopics"]
            if not isinstance(subtopics, list) or any(not isinstance(item, str) for item in subtopics):
                raise HTTPException(status_code=400, detail="subtopics must be an array of taxonomy topic names")
            category_topics = {
                str(topic.get("name")) for topic in allowed_categories.get(target_category, {}).get("subtopics", [])
                if isinstance(topic, dict) and topic.get("name")
            }
            unknown_topics = [topic for topic in subtopics if topic not in category_topics]
            if unknown_topics:
                raise HTTPException(status_code=400, detail=f"Unknown subtopic for {target_category}: {unknown_topics[0]}")
        event: dict[str, Any] = {"publication_id": publication_id, "updated_at": updated_at}
        if status is not None:
            event["status"] = status
            event["selected"] = status == "selected"
        if category_choice is not None:
            event["category"] = category_choice
        if "subtopics" in decision:
            event["subtopics"] = decision["subtopics"]
        if decision.get("priority") is not None:
            try:
                event["priority"] = max(1, int(decision["priority"]))
            except (TypeError, ValueError) as error:
                raise HTTPException(status_code=400, detail="priority must be a positive integer") from error
        if "reason" in decision:
            event["reason"] = str(decision["reason"])[:2000] if decision.get("reason") else None
        events.append(event)
    if not events:
        return {"saved": 0, "override_count": len(selection_overrides()[0]), "regenerate_required": False,
                "manifest_stale": False}

    from src.selection.overrides import append_selection_decisions, load_selection_overrides
    append_selection_decisions(OVERRIDES_FILE, events)
    overrides, _ = load_selection_overrides(DATA_ROOT)
    from scripts.build_catalog import apply_overrides as apply_catalog_overrides, make_catalog_row
    category_names = {item["id"]: item["name"] for item in taxonomy_value.get("categories", [])}
    projected_rows = []
    for event in events:
        publication_id = event["publication_id"]
        record_offset, _ = catalog_by_id[publication_id]
        record = read_catalog_record(record_offset)
        record = apply_catalog_overrides(record, overrides)
        projected_rows.append(make_catalog_row(record, category_names, record_offset))

    connection = get_connection(read_only=False)
    try:
        connection.execute("BEGIN TRANSACTION")
        for row in projected_rows:
            connection.execute(
                "UPDATE catalog SET selection_status = ?, is_selected = ?, priority_rank = ?, category = ?, "
                "category_name = ?, subtopics = ?, subjects_text = ?, search_text = ? WHERE publication_id = ?",
                [row["selection_status"], row["is_selected"], row["priority_rank"], row["category"],
                 row["category_name"], row["subtopics"], row["subjects_text"], row["search_text"], row["publication_id"]],
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    os.utime(CATALOG_DB, None)
    global _INDEX_DECISION_SIGNATURE
    _INDEX_DECISION_SIGNATURE = decision_log_signature()
    selection_overrides(refresh=True)
    return {"saved": len(events), "override_count": len(overrides), "regenerate_required": True,
            "manifest_stale": True}


@app.post("/api/manifests/regenerate")
def regenerate_manifests() -> dict[str, Any]:
    global _INDEX_DECISION_SIGNATURE
    try:
        from scripts.build_final_manifests import generate
        from scripts.build_catalog import generate_catalog
        result = generate()
        catalog_result = generate_catalog()
        _INDEX_DECISION_SIGNATURE = decision_log_signature()
    except Exception as error:
        raise HTTPException(status_code=500, detail=f"Manifest regeneration failed: {error}") from error
    return {"manifests": result, "catalog": catalog_result}


@app.get("/api/assistant/search")
def assistant_search(q: str, category: str | None = None, limit: int = Query(8, ge=1, le=20)) -> dict[str, Any]:
    result = catalog_search(q=q, category=category, selected_only=True, page=1, page_size=limit, sort="score", order="desc",
                            resource_type=None, status=None, year_from=None, year_to=None, topic=None,
                            education_level=None, publisher=None, open_access=None)
    citations = [{"id": item.get("publication_id"), "title": item.get("title"), "doi": item.get("identifiers", {}).get("doi"),
                  "category": item.get("classification", {}).get("primary_category"), "resource_type": item.get("resource_type")}
                 for item in result["items"]]
    return {
        "query": q,
        "answer": f"Found {result['total']} catalog records matching these terms. Results below are bibliographic metadata only; no document text was acquired or inferred.",
        "citations": citations,
    }
