from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from ..selection.optimize import SelectionResult


def write_manifest(path: str | Path, result: SelectionResult) -> int:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as handle:
        for decision in result.selected:
            handle.write(json.dumps(decision.to_manifest_record(), sort_keys=True) + "\n")
    return len(result.selected)


def write_json_manifest(path: str | Path, records: Iterable[dict[str, Any]]) -> int:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    temporary = output.with_suffix(output.suffix + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            handle.write("[\n")
            for record in records:
                if count:
                    handle.write(",\n")
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True))
                count += 1
            handle.write("\n]\n")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return count


def write_jsonl_manifest(path: str | Path, records: Iterable[dict[str, Any]]) -> int:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(output.suffix + ".tmp")
    count = 0
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
                count += 1
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return count


def write_simplified_manifest(path: str | Path, records: Iterable[dict[str, Any]]) -> int:
    simplified = []
    for index, record in enumerate(records, start=1):
        identifiers = record.get("identifiers", {})
        category = record.get("classification", {}).get("primary_category")
        stable_id = identifiers.get("openalex") or identifiers.get("doi") or record.get("publication_id")
        if not stable_id or not record.get("title"):
            continue
        simplified.append(
            {
                "id": stable_id,
                "title": record["title"],
                "doi": identifiers.get("doi"),
                "category": category,
                "priority": index,
            }
        )
    return write_json_manifest(path, simplified)
