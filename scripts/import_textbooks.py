"""Import verified pilot and live Open Textbook Library metadata into catalog JSONL."""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = Path(os.environ.get("LIBGEN_DATA_ROOT", ROOT / "data")).expanduser().resolve()
CATALOG = DATA_ROOT / "catalog/catalog.jsonl"
ADDITIONS = DATA_ROOT / "catalog/catalog_additions.jsonl"
TAXONOMY_ID = "cs_software"
TAXONOMY_NAME = "Computer Science & Software Engineering"
SUBTOPIC = "Object-oriented programming"
OTL_BASE = "https://open.umn.edu/opentextbooks"


def normalized(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (value or "").casefold())


def keys(record: dict[str, Any]) -> set[str]:
    book = record.get("book_metadata") or {}
    ids = record.get("identifiers") or {}
    result = {"title:" + normalized(record.get("title"))}
    for value in (ids.get("isbn"), book.get("isbn13"), book.get("isbn10")):
        if value:
            result.add("isbn:" + normalized(str(value)))
    return result


def pilot_record(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "publication_id": item["id"], "title": item["title"], "authors": item.get("authors", []),
        "publication_year": item.get("publication_year"), "publication_type": "book",
        "resource_type": "textbook", "identifiers": {"isbn": item.get("isbn_13")},
        "classification": {"primary_category": TAXONOMY_ID, "subtopics": item.get("subtopics", [SUBTOPIC]), "keywords": item.get("keywords", [])},
        "book_metadata": {
            "edition": item.get("edition"), "publisher": item.get("publisher"),
            "isbn13": item.get("isbn_13"), "description": item.get("description"),
            "educational_levels": [item["education_level"]] if item.get("education_level") else [],
            "language": item.get("language"), "cover_image_reference": item.get("cover_url"),
            "available_formats": [{"type": f, "url": item.get("source_url")} for f in item.get("available_formats", [])],
            "source_subjects": item.get("subtopics", [SUBTOPIC]),
        },
        "access": {"license": item.get("license"), "open_access": item.get("open_access", True),
                   "authorized_locations": item.get("authorized_locations", []),
                   "download_status": "not_downloaded", "estimated_size_bytes": item.get("estimated_size_bytes"), "actual_size_bytes": None},
        "selection": {"status": "selected", "selected": True, "priority_rank": item.get("priority_rank")},
        "provenance": {**(item.get("provenance") or {}), "source_url": item.get("source_url"),
                       "metadata_sources": ["verified pilot metadata"]},
    }


def discovery_record(item: dict[str, Any]) -> dict[str, Any]:
    authors = [c.get("name") for c in item.get("contributors", []) if c.get("name")]
    publishers = [p.get("name") for p in item.get("publishers", []) if p.get("name")]
    source_url = f"{OTL_BASE}/textbooks/{item['id']}"
    formats = [{"type": f.get("type"), "url": f.get("url")} for f in item.get("formats", []) if f.get("type")]
    urls = list(dict.fromkeys(f["url"] for f in formats if f.get("url")))
    cover = item.get("cover_image_url") or item.get("cover_url")
    isbn = item.get("isbn13")
    return {
        "publication_id": f"otl:{item['id']}", "title": item["title"], "authors": authors,
        "publication_year": item.get("copyright_year"), "publication_type": "book", "resource_type": "textbook",
        "identifiers": {"isbn": isbn},
        "classification": {"primary_category": TAXONOMY_ID, "subtopics": [SUBTOPIC],
                           "keywords": [s.get("name") for s in item.get("subjects", []) if s.get("name")]},
        "book_metadata": {"edition": item.get("edition_statement"), "publisher": publishers,
                          "isbn13": isbn, "description": item.get("description"),
                          "educational_levels": [], "language": item.get("language"),
                          "cover_image_reference": cover, "available_formats": formats,
                          "source_subjects": [s.get("name") for s in item.get("subjects", []) if s.get("name")],
                          "open_textbook_library_id": item.get("id")},
        "access": {"license": item.get("license"), "open_access": True,
                   "authorized_locations": urls or [source_url], "download_status": "not_downloaded",
                   "estimated_size_bytes": None, "actual_size_bytes": None},
        "selection": {"status": "discovered", "selected": False},
        "provenance": {"source_url": source_url, "metadata_sources": ["Open Textbook Library API"],
                       "metadata_verified_at": item.get("updated_at")},
    }


def read_catalog() -> tuple[list[str], set[str]]:
    lines = CATALOG.read_text(encoding="utf-8").splitlines() if CATALOG.exists() else []
    seen: set[str] = set()
    for line in lines:
        if line.strip():
            try:
                seen.update(keys(json.loads(line)))
            except json.JSONDecodeError:
                continue
    return lines, seen


def append_records(records: list[dict[str, Any]], *, merge_existing: bool = False) -> int:
    CATALOG.parent.mkdir(parents=True, exist_ok=True)
    lines, seen = read_catalog()
    # Preserve existing records byte for byte and avoid duplicate new rows by ID, ISBN, or title.
    ids = set()
    for line in lines:
        try: ids.add(json.loads(line).get("publication_id"))
        except json.JSONDecodeError: pass
    additions = []
    replacements: dict[str, str] = {}
    overlay_updates: dict[str, dict[str, Any]] = {}
    existing_rows: dict[str, dict[str, Any]] = {}
    for index, line in enumerate(lines):
        try:
            existing_rows[str(json.loads(line).get("publication_id"))] = json.loads(line)
        except json.JSONDecodeError:
            continue
    for record in records:
        record_keys = keys(record)
        matched = next((row for row in existing_rows.values() if keys(row) & record_keys), None) if merge_existing else None
        if matched:
            book = dict(matched.get("book_metadata") or {})
            pilot_book = record["book_metadata"]
            # Pilot metadata is explicitly verified and may describe a newer edition.
            book.update({k: v for k, v in pilot_book.items() if v not in (None, [], "")})
            book["pilot_source_id"] = record["publication_id"]
            book["pilot_verified_metadata"] = True
            access = dict(matched.get("access") or {})
            access.update({k: v for k, v in record["access"].items() if v is not None})
            provenance = dict(matched.get("provenance") or {})
            provenance["pilot_source_id"] = record["publication_id"]
            provenance["pilot_source_url"] = record["provenance"].get("source_url")
            provenance["metadata_sources"] = list(dict.fromkeys([*(provenance.get("metadata_sources") or []), "verified pilot metadata"]))
            identifiers = dict(matched.get("identifiers") or {})
            pilot_identifiers = record.get("identifiers") or {}
            identifiers.update({k: v for k, v in pilot_identifiers.items() if v})
            merged = dict(matched, title=record.get("title") or matched.get("title"), identifiers=identifiers,
                          authors=record.get("authors") or matched.get("authors"), book_metadata=book,
                          access=access, provenance=provenance)
            merged["publication_year"] = record.get("publication_year") or matched.get("publication_year")
            merged["classification"] = record["classification"]
            merged["selection"] = record["selection"]
            target_id = str(matched.get("publication_id"))
            replacements[target_id] = json.dumps(merged, ensure_ascii=False, separators=(",", ":"))
            overlay_updates[target_id] = merged
            continue
        if record["publication_id"] in ids or record_keys & seen:
            continue
        additions.append(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
        overlay_updates[str(record["publication_id"])] = record
        ids.add(record["publication_id"])
        seen.update(record_keys)
    replacement_count = len(replacements)
    if replacements:
        rebuilt = []
        for line in lines:
            try:
                row_id = str(json.loads(line).get("publication_id"))
                rebuilt.append(replacements.pop(row_id, line))
            except json.JSONDecodeError:
                rebuilt.append(line)
        lines = rebuilt
    if additions or replacement_count:
        CATALOG.write_text("\n".join([*lines, *additions]) + "\n", encoding="utf-8")
    if overlay_updates:
        ADDITIONS.parent.mkdir(parents=True, exist_ok=True)
        prior: dict[str, dict[str, Any]] = {}
        if ADDITIONS.exists():
            for line in ADDITIONS.read_text(encoding="utf-8").splitlines():
                try:
                    old = json.loads(line)
                    prior[str(old.get("publication_id"))] = old
                except json.JSONDecodeError:
                    continue
        prior.update(overlay_updates)
        temporary = ADDITIONS.with_suffix(".jsonl.tmp")
        temporary.write_text("".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in prior.values()), encoding="utf-8")
        temporary.replace(ADDITIONS)
    return len(additions) + replacement_count


def import_pilot(path: Path) -> int:
    records = [pilot_record(item) for item in (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip())]
    return append_records(records, merge_existing=True)


def discover(target: int = 20) -> int:
    client = httpx.Client(headers={"User-Agent": "LibGen textbook metadata pilot/1.0"}, timeout=30, follow_redirects=True)
    found: list[dict[str, Any]] = []
    _, seen = read_catalog()
    for query in ("programming", "object oriented", "software development", "computer science programming"):
        page = 1
        while len(found) < target:
            response = client.get(f"{OTL_BASE}/textbooks.json", params={"q": query, "page": page})
            response.raise_for_status()
            payload = response.json()
            rows = payload.get("data", [])
            for brief in rows:
                # Fetch canonical detail for verified authors, identifiers, source metadata and license.
                detail_response = client.get(f"{OTL_BASE}/textbooks/{brief['id']}.json")
                detail_response.raise_for_status()
                detail = detail_response.json().get("data", {})
                haystack = " ".join([detail.get("title", ""), detail.get("description", "")]).casefold()
                if not any(term in haystack for term in ("programming", "software", "computer science", "object-oriented", "object oriented", "java", "python", "c++")):
                    continue
                candidate = discovery_record(detail)
                candidate_keys = keys(candidate)
                if candidate_keys & seen:
                    continue
                seen.update(candidate_keys)
                found.append(candidate)
                if len(found) >= target: break
            if not payload.get("links", {}).get("next") or not rows: break
            page += 1
        if len(found) >= target: break
    added = append_records(found)
    print(json.dumps({"source": "Open Textbook Library API", "validated_candidates": len(found), "new_records": added,
                      "target": target, "note": "Metadata only; document files were not requested."}, indent=2))
    return added


def discover_open_library(target: int = 20) -> int:
    """Run a small live Open Library search and import unique book metadata only."""
    _, seen = read_catalog()
    client = httpx.Client(headers={"User-Agent": "LibGen textbook metadata pilot/1.0 (catalog discovery)"}, timeout=15, follow_redirects=True)
    candidates: list[dict[str, Any]] = []
    offset = 0
    while len(candidates) < target and offset < 1000:
        response = client.get("https://openlibrary.org/search.json", params={
            "q": "subject:programming", "fields": "key,title,author_name,first_publish_year,isbn,cover_i,edition_count,subject,language",
            "limit": 100, "offset": offset,
        })
        response.raise_for_status()
        docs = response.json().get("docs", [])
        if not docs:
            break
        for doc in docs:
            title = str(doc.get("title") or "")
            title_lower = title.casefold()
            subjects = [str(value) for value in doc.get("subject", [])]
            subject_text = " ".join(subjects).casefold()
            relevant = any(word in title_lower for word in ("programming", "java", "python", "c++", "javascript", "software development", "object-oriented"))
            if not relevant or not doc.get("author_name") or not doc.get("key", "").startswith("/works/"):
                continue
            isbns = list(dict.fromkeys(str(value) for value in (doc.get("isbn") or []) if value))
            record = {
                "publication_id": "openlibrary:" + doc["key"].rsplit("/", 1)[-1], "title": title,
                "authors": doc["author_name"], "publication_year": doc.get("first_publish_year"),
                "publication_type": "book", "resource_type": "textbook",
                "identifiers": {"isbn": next((v for v in isbns if len(v.replace('-', '')) == 13), isbns[0] if isbns else None),
                                "open_library_work": doc["key"]},
                "classification": {"primary_category": TAXONOMY_ID,
                                   "subtopics": [SUBTOPIC] if "object-oriented" in subject_text or "object oriented" in subject_text else ["Programming languages"],
                                   "keywords": subjects[:30]},
                "book_metadata": {"edition": None, "publisher": None, "isbn13": next((v for v in isbns if len(v.replace('-', '')) == 13), None),
                                  "isbn10": next((v for v in isbns if len(v.replace('-', '')) == 10), None),
                                  "educational_levels": [], "cover_image_reference": f"https://covers.openlibrary.org/b/id/{doc['cover_i']}-L.jpg?default=false" if doc.get("cover_i") else None,
                                  "available_formats": [], "source_subjects": subjects[:30], "edition_count": doc.get("edition_count")},
                "access": {"license": None, "open_access": None, "authorized_locations": ["https://openlibrary.org" + doc["key"]],
                           "download_status": "not_downloaded", "estimated_size_bytes": None, "actual_size_bytes": None},
                "selection": {"status": "discovered", "selected": False},
                "provenance": {"source_url": "https://openlibrary.org" + doc["key"], "metadata_sources": ["Open Library Search API"],
                               "bibliographic_validation": "title, authors, publication year and identifiers read from live Open Library work search record"},
            }
            record_keys = keys(record)
            if record_keys & seen:
                continue
            seen.update(record_keys)
            candidates.append(record)
            if len(candidates) >= target:
                break
        offset += len(docs)
    added = append_records(candidates)
    print(json.dumps({"source": "Open Library Search API", "validated_candidates": len(candidates), "new_records": added,
                      "target": target, "offset_scanned": offset,
                      "note": "Metadata only; no full-text or image downloads."}, indent=2))
    return added


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["pilot", "discover", "discover-open-library"])
    parser.add_argument("--path", type=Path, default=ROOT / "textbooks_pilot.jsonl")
    parser.add_argument("--target", type=int, default=20)
    args = parser.parse_args()
    if args.mode == "pilot": print(json.dumps({"added": import_pilot(args.path)}))
    elif args.mode == "discover": discover(args.target)
    else: discover_open_library(args.target)
