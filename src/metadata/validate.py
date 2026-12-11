from __future__ import annotations

from dataclasses import dataclass
from typing import Any


REQUIRED_TOP_LEVEL = {
    "publication_id", "title", "authors", "publication_year", "publication_type", "venue",
    "identifiers", "classification", "metrics", "selection", "access", "provenance",
}
IDENTIFIER_FIELDS = {"openalex", "doi", "semantic_scholar", "arxiv", "dblp", "pmid", "isbn"}


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: str
    message: str


def validate_manifest_record(record: dict[str, Any]) -> tuple[ValidationIssue, ...]:
    issues: list[ValidationIssue] = []
    missing = REQUIRED_TOP_LEVEL - record.keys()
    if missing:
        issues.append(ValidationIssue("schema.missing_fields", f"Missing top-level fields: {sorted(missing)}"))
    if not isinstance(record.get("title"), str) or not record.get("title", "").strip():
        issues.append(ValidationIssue("publication.title", "A non-empty title is required"))
    if not isinstance(record.get("identifiers"), dict):
        issues.append(ValidationIssue("identifiers.type", "identifiers must be an object"))
    else:
        unknown = record["identifiers"].keys() - IDENTIFIER_FIELDS
        if unknown:
            issues.append(ValidationIssue("identifiers.unknown", f"Unknown identifier keys: {sorted(unknown)}"))
        # publication_id may be a source-namespaced identifier (for example
        # `otl:123` or `openlibrary:OL...`) when the source has no ISBN/DOI.
        if not any(record["identifiers"].get(key) for key in IDENTIFIER_FIELDS) and not record.get("publication_id"):
            issues.append(ValidationIssue("identifiers.missing", "At least one stable source identifier is required"))
    if record.get("access", {}).get("download_status") != "not_downloaded":
        issues.append(ValidationIssue("acquisition.unexpected", "Phase 1-3 manifests must not represent downloaded documents"))
    return tuple(issues)


def validate_manifest_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    invalid = []
    for index, record in enumerate(records):
        errors = validate_manifest_record(record)
        if errors:
            invalid.append({"index": index, "issues": [{"code": issue.code, "message": issue.message} for issue in errors]})
    return {"record_count": len(records), "valid_count": len(records) - len(invalid), "invalid": invalid}
