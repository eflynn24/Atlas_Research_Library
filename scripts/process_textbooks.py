from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.selection.bm25 import BM25Index, tokenize


OTL_ROOT = ROOT / "data" / "raw_metadata" / "open_textbook_library"
OL_ROOT = ROOT / "data" / "raw_metadata" / "open_library"
OUTPUT = ROOT / "data" / "manifests" / "textbooks_v1"
CHECKPOINT = ROOT / "data" / "checkpoints" / "textbooks_v1.json"
STOPWORDS = {"and", "or", "the", "of", "for", "in", "to", "with", "a", "an", "on", "by", "&"}


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            count += 1
    return count


def write_json_array(path: Path, records: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as handle:
        handle.write("[\n")
        for record in records:
            if count:
                handle.write(",\n")
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True))
            count += 1
        handle.write("\n]\n")
    return count


def read_jsonl_files(root: Path) -> Iterable[tuple[dict[str, Any], Path]]:
    for path in sorted(root.glob("*.jsonl")):
        with path.open("r", encoding="utf-8") as handle:
            for number, line in enumerate(handle, 1):
                if line.strip():
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError as error:
                        raise ValueError(f"Invalid JSON at {path}:{number}") from error
                    yield record, path


def normalize_isbn(value: Any) -> str | None:
    if not value:
        return None
    candidate = re.sub(r"[^0-9Xx]", "", str(value)).upper()
    if len(candidate) in (10, 13):
        return candidate
    return None


def checksum_isbn13(value: str | None) -> bool:
    return bool(value and len(value) == 13 and value.isdigit() and sum(
        int(digit) * (1 if index % 2 == 0 else 3) for index, digit in enumerate(value)
    ) % 10 == 0)


def canonical_text(value: str) -> str:
    return " ".join(tokenize(value))


def record_text(record: dict[str, Any]) -> str:
    contributors = " ".join(
        str(item.get("name") or item.get("full_name") or "")
        for item in record.get("contributors", []) if isinstance(item, dict)
    )
    subjects = " ".join(
        str(item.get("name") or "") if isinstance(item, dict) else str(item)
        for item in record.get("subjects", record.get("subject", []))
    )
    return " ".join(str(value or "") for value in (
        record.get("title"), record.get("subtitle"), record.get("description"),
        contributors, subjects, record.get("source_query"),
    ))


def authors_for(record: dict[str, Any]) -> list[str]:
    if record.get("metadata_source") == "open_library":
        return list(dict.fromkeys(str(item) for item in record.get("author_name", []) if item))
    return list(dict.fromkeys(
        str(item.get("name") or item.get("full_name"))
        for item in record.get("contributors", [])
        if isinstance(item, dict) and (item.get("name") or item.get("full_name"))
    ))


def ol_work_id(record: dict[str, Any]) -> str | None:
    key = record.get("key")
    if isinstance(key, str) and key.startswith("/works/"):
        return key.rsplit("/", 1)[-1]
    return None


def load_sources() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, set[int]]]:
    otl_by_id: dict[str, dict[str, Any]] = {}
    for record, _path in read_jsonl_files(OTL_ROOT):
        identifier = f"otl:{record.get('id')}" if record.get("id") is not None else None
        if identifier:
            prior = otl_by_id.setdefault(identifier, dict(record))
            # Keep the richest source representation when a subject endpoint repeats a record.
            if len(record_text(record)) > len(record_text(prior)):
                prior.update(record)

    ol_by_work: dict[str, dict[str, Any]] = {}
    for record, _path in read_jsonl_files(OL_ROOT):
        work = ol_work_id(record)
        if not work:
            continue
        prior = ol_by_work.setdefault(work, dict(record))
        for key, value in record.items():
            if value and not prior.get(key):
                prior[key] = value
        prior["source_queries"] = sorted(set(prior.get("source_queries", [])) | {str(record.get("source_query") or "")})

    mapping = read_json(ROOT / "config" / "textbook_taxonomy.json")["categories"]
    scope_ids = {category: {int(item["id"]) for item in subjects} for category, subjects in mapping.items()}
    return otl_by_id, ol_by_work, scope_ids


def source_category_hints(record: dict[str, Any], category_ids: list[str]) -> set[str]:
    hints: set[str] = set()
    query_text = " ".join(record.get("source_queries", [record.get("source_query", "")]))
    query_tokens = set(tokenize(query_text))
    for category_id in category_ids:
        words = set(tokenize(category_id.replace("_", " "))) - STOPWORDS
        if words and words.issubset(query_tokens):
            hints.add(category_id)
    return hints


def score_category(record: dict[str, Any], category: dict[str, Any], scope_ids: set[int]) -> tuple[float, list[str], bool]:
    title = canonical_text(str(record.get("title") or ""))
    content = canonical_text(record_text(record))
    subject_ids = {
        int(item["id"]) for item in record.get("subjects", [])
        if isinstance(item, dict) and str(item.get("id", "")).isdigit()
    }
    scope_match = bool(subject_ids & scope_ids)
    matched: list[str] = []
    evidence = 0.0
    for subtopic in category.get("subtopics", []):
        name = str(subtopic.get("name") or "")
        tokens = set(tokenize(name)) - STOPWORDS
        if not tokens:
            continue
        phrase = canonical_text(name)
        if phrase and phrase in title:
            evidence += 1.0
            matched.append(name)
        elif phrase and phrase in content:
            evidence += 0.70
            matched.append(name)
        else:
            overlap = len(tokens & set(content.split())) / len(tokens)
            if overlap >= 0.75:
                evidence += overlap * 0.45
                matched.append(name)
    max_score = max(1, len(category.get("subtopics", [])))
    lexical = evidence / max_score
    # Verified catalog subject membership is discovery evidence, not a claim of exact topic equivalence.
    score = min(1.0, lexical * 3.5 + (0.10 if scope_match else 0.0))
    return score, matched, scope_match


def merge_open_library(otl: dict[str, Any], ol: dict[str, Any]) -> dict[str, Any]:
    merged = dict(otl)
    merged["_otl_id"] = otl.get("id")
    merged["metadata_sources"] = ["open_textbook_library", "open_library"]
    merged["open_library"] = {
        "work_id": ol_work_id(ol),
        "edition_ids": ol.get("edition_key", []),
        "cover_edition_id": ol.get("cover_edition_key"),
        "cover_id": ol.get("cover_i"),
        "edition_count": ol.get("edition_count"),
        "page_count": ol.get("number_of_pages_median"),
        "subjects": ol.get("subject", []),
        "publishers": ol.get("publisher", []),
        "authors": ol.get("author_name", []),
        "first_publish_year": ol.get("first_publish_year"),
    }
    return merged


def textbook_candidate(record: dict[str, Any]) -> bool:
    subject_words = " ".join(str(s) for s in record.get("subject", [])).casefold()
    return any(term in subject_words for term in ("textbook", "college textbooks", "textbooks"))


def educational_levels(record: dict[str, Any]) -> list[str]:
    subjects = record.get("subjects", record.get("subject", [])) or []
    if not isinstance(subjects, list):
        subjects = [subjects]
    subject_text = " ".join(
        str(item.get("name") or "") if isinstance(item, dict) else str(item)
        for item in subjects
    )
    text = " ".join(str(record.get(field) or "") for field in ("title", "subtitle", "description"))
    text = (text + " " + subject_text).casefold()
    rules = {
        "undergraduate": ("undergraduate", "undergrad", "college-level", "college course"),
        "graduate": ("graduate", "postgraduate", "graduate-level"),
        "introductory": ("introductory", "introduction to", "beginner", "for beginners"),
        "advanced": ("advanced", "upper-level", "senior-level"),
        "professional": ("professional", "practitioners", "industry professionals"),
        "reference": ("reference book", "handbook", "desk reference", "quick reference", "reference manual"),
    }
    return [level for level, indicators in rules.items() if any(term in text for term in indicators)]


def formats_for(record: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in record.get("formats", []):
        if isinstance(item, dict):
            result.append({
                "type": item.get("type"),
                "url": item.get("url"),
                "price_cents": (item.get("price") or {}).get("cents") if isinstance(item.get("price"), dict) else None,
            })
    return result


def build_book(record: dict[str, Any], category: dict[str, Any], score: float, matched: list[str],
               scope_match: bool, rank: int, weights: dict[str, float]) -> dict[str, Any]:
    is_otl = record.get("metadata_source") != "open_library"
    work_id = record.get("open_library", {}).get("work_id") if record.get("open_library") else ol_work_id(record)
    isbn13 = normalize_isbn(record.get("isbn13"))
    isbn10 = normalize_isbn(record.get("isbn10"))
    if not isbn13:
        isbn13 = next((normalize_isbn(value) for value in record.get("isbn", []) if len(normalize_isbn(value) or "") == 13), None)
    if not isbn10:
        isbn10 = next((normalize_isbn(value) for value in record.get("isbn", []) if len(normalize_isbn(value) or "") == 10), None)
    if is_otl:
        kind = "textbook"
    elif textbook_candidate(record):
        kind = "textbook"
    elif any("reference" in str(subject).casefold() or "manual" in str(subject).casefold() for subject in record.get("subject", [])):
        kind = "reference_book"
    else:
        kind = "book_candidate"

    description = record.get("description")
    publisher_values = []
    for publisher in record.get("publishers", []):
        if isinstance(publisher, dict) and publisher.get("name"):
            publisher_values.append(str(publisher["name"]))
    if not publisher_values and record.get("publisher"):
        publisher_values = [str(value) for value in record["publisher"] if value]
    publisher_values = list(dict.fromkeys(publisher_values))
    year = record.get("copyright_year") or record.get("first_publish_year")
    try:
        year = int(year) if year is not None else None
    except (TypeError, ValueError):
        year = None
    open_library = record.get("open_library", {})
    if not open_library and not is_otl:
        open_library = {
            "work_id": ol_work_id(record),
            "edition_ids": record.get("edition_key", []),
            "cover_edition_id": record.get("cover_edition_key"),
            "cover_id": record.get("cover_i"),
            "edition_count": record.get("edition_count"),
            "page_count": record.get("number_of_pages_median"),
            "subjects": record.get("subject", []),
            "publishers": record.get("publisher", []),
            "authors": record.get("author_name", []),
            "first_publish_year": record.get("first_publish_year"),
        }
    isbn = isbn13 or isbn10
    oid = open_library.get("work_id") or work_id
    otl_id = record.get("_otl_id", record.get("id") if is_otl else None)
    publication_id = f"openlibrary:{oid}" if oid else f"otl:{otl_id}" if otl_id is not None else "book:" + hashlib.sha1(
        canonical_text(str(record.get("title") or "")).encode("utf-8")
    ).hexdigest()[:16]

    reviews = [r for r in record.get("reviews", []) if isinstance(r, dict)]
    rating_fields = ("comprehensiveness_rating", "accuracy_rating", "relevance_rating", "clarity_rating", "consistency_rating", "organization_rating")
    review_scores = [float(review[key]) for review in reviews for key in rating_fields if isinstance(review.get(key), (int, float))]
    observed_quality = (sum(review_scores) / len(review_scores) / 5) if review_scores else None
    text = (str(record.get("title") or "") + " " + str(description or "")).casefold()
    has_exercises = any(term in text for term in ("exercises", "practice problems", "problem sets", "end-of-chapter problems"))
    page_count = open_library.get("page_count") or record.get("page_count")
    components = {
        "subject_relevance": score,
        "comprehensiveness": min(1.0, len(description) / 2500) if isinstance(description, str) and description else None,
        "educational_quality": observed_quality,
        "university_adoption": None,
        "technical_depth": None,
        "author_credibility": None,
        "edition_relevance": None,
        "practical_exercises": 1.0 if has_exercises else None,
    }
    available = [(weights[key], value) for key, value in components.items() if key in weights and value is not None]
    composite = sum(weight * value for weight, value in available) / sum(weight for weight, _ in available) if available else None

    subject_items = record.get("subjects", []) if is_otl else record.get("subject", [])
    subject_names = [str(item.get("name") or "") if isinstance(item, dict) else str(item) for item in subject_items]
    formats = formats_for(record) if is_otl else []
    license_name = record.get("license") if is_otl else None
    authorized_locations = list(dict.fromkeys(str(item["url"]) for item in formats if item.get("url") and (not item.get("price_cents") or item.get("price_cents") == 0)))
    cover_id = open_library.get("cover_id")
    cover = f"https://covers.openlibrary.org/b/id/{cover_id}-M.jpg" if cover_id else None
    isbn13_valid = checksum_isbn13(isbn13)
    identifier_map = {
        "openalex": None, "doi": record.get("doi"), "semantic_scholar": None, "arxiv": None,
        "dblp": None, "pmid": None, "isbn": isbn,
    }
    source_labels = list(record.get("metadata_sources", ["open_textbook_library"] if is_otl else ["open_library"]))
    selection_state = "selected" if kind == "textbook" and (is_otl or textbook_candidate(record)) else "needs_review"
    return {
        "publication_id": publication_id,
        "title": record.get("title"),
        "authors": authors_for(record),
        "publication_year": year,
        "publication_type": "book",
        "venue": publisher_values[0] if publisher_values else None,
        "identifiers": identifier_map,
        "classification": {
            "primary_category": category["id"],
            "secondary_categories": [],
            "subtopics": matched,
            "openalex_topics": [], "arxiv_categories": [],
            "keywords": list(dict.fromkeys(subject_names)),
        },
        "metrics": {
            "citation_count": None, "normalized_citation_percentile": None,
            "bm25_score": None, "relevance_score": score,
            "venue_score": None, "composite_score": composite,
        },
        "selection": {
            "selected": selection_state == "selected",
            "tier": "textbook" if selection_state == "selected" else None,
            "reason": (
                "Listed as a textbook by the Open Textbook Library; ranked using observed subject relevance, description completeness, "
                "review-derived educational-quality dimensions and explicit exercise indicators. Adoption and author-credibility scores are unavailable."
                if is_otl else
                "Open Library record found through a targeted book query; textbook status is explicit only when its source subject metadata says textbook. Otherwise retained for review."
            ),
            "priority_rank": rank if selection_state == "selected" else None,
            "status": selection_state,
        },
        "access": {
            "open_access": bool(license_name and authorized_locations) if is_otl else None,
            "license": license_name,
            "authorized_locations": authorized_locations,
            "estimated_size_bytes": 20_000_000,
            "actual_size_bytes": None,
            "download_status": "not_downloaded",
        },
        "provenance": {
            "metadata_sources": source_labels,
            "retrieved_at": record.get("retrieved_at"),
        },
        "resource_type": kind,
        "book_metadata": {
            "subtitle": record.get("subtitle"),
            "publisher": publisher_values,
            "edition": record.get("edition_statement"),
            "isbn10": isbn10,
            "isbn13": isbn13,
            "isbn13_checksum_valid": isbn13_valid if isbn13 else None,
            "open_textbook_library_id": otl_id,
            "open_library_work_id": oid,
            "open_library_edition_ids": open_library.get("edition_ids", []),
            "canonical_work_id": f"openlibrary:{oid}" if oid else f"otl:{otl_id}" if otl_id is not None else publication_id,
            "edition_count": open_library.get("edition_count"),
            "edition_selection_note": "Open Library search metadata provides an edition group but does not establish which edition is latest; no edition was promoted on that basis.",
            "educational_levels": educational_levels(record),
            "description": description,
            "table_of_contents": None,
            "page_count": page_count,
            "available_formats": formats,
            "cover_image_reference": cover,
            "cover_id": cover_id,
            "source_subjects": subject_names,
            "source_query": record.get("source_query"),
            "textbook_review_count": record.get("textbook_reviews_count"),
            "review_institutions": sorted({str(item.get("institution_name")) for item in reviews if item.get("institution_name")}),
            "university_adoption_evidence": None,
            "selection_components": components,
            "estimated_size_basis": "20,000,000 bytes/book planning estimate; not a measured file size",
        },
    }


def process() -> dict[str, Any]:
    taxonomy = read_json(ROOT / "config" / "taxonomy.json")
    weights_config = read_json(ROOT / "config" / "textbook_scoring_weights.json") if (ROOT / "config" / "textbook_scoring_weights.json").exists() else None
    if weights_config:
        weights = weights_config["weights"]
    else:
        import yaml
        weight_yaml = yaml.safe_load((ROOT / "config" / "ranking_weights.yaml").read_text(encoding="utf-8"))
        weights = weight_yaml.get("textbook_scoring_weights", {})
    categories = taxonomy["categories"]
    category_ids = [item["id"] for item in categories]
    otl_by_id, ol_by_work, scope_ids = load_sources()

    ol_by_isbn: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for ol in ol_by_work.values():
        for value in ol.get("isbn", []):
            normalized = normalize_isbn(value)
            if normalized:
                ol_by_isbn[normalized].append(ol)

    candidates: list[dict[str, Any]] = []
    seen_isbns: set[str] = set()
    for otl in otl_by_id.values():
        book = dict(otl)
        book["_metadata_source"] = "open_textbook_library"
        matched_ol = None
        for key in (normalize_isbn(otl.get("isbn13")), normalize_isbn(otl.get("isbn10"))):
            if key and ol_by_isbn.get(key):
                matched_ol = max(ol_by_isbn[key], key=lambda item: (bool(item.get("cover_i")), len(item.get("edition_key", []))))
                break
        if matched_ol:
            book = merge_open_library(otl, matched_ol)
            book["_metadata_source"] = "open_textbook_library"
        book["_otl_id"] = otl.get("id")
        candidates.append(book)
        for key in (normalize_isbn(otl.get("isbn13")), normalize_isbn(otl.get("isbn10"))):
            if key:
                seen_isbns.add(key)

    for ol in ol_by_work.values():
        isbns = {normalize_isbn(value) for value in ol.get("isbn", [])}
        if isbns & seen_isbns:
            continue
        ol = dict(ol)
        ol["_metadata_source"] = "open_library"
        ol["source_queries"] = [ol.get("source_query", "")]
        candidates.append(ol)

    by_category: dict[str, list[tuple[float, dict[str, Any], list[str], bool]]] = {key: [] for key in category_ids}
    candidate_category_counts: Counter[str] = Counter()
    selected_category_counts: Counter[str] = Counter()
    all_seen_keys: set[str] = set()
    for record in candidates:
        if not record.get("title"):
            continue
        isbn_keys = {normalize_isbn(record.get("isbn13")), normalize_isbn(record.get("isbn10"))}
        isbn_keys |= {normalize_isbn(value) for value in record.get("isbn", [])}
        isbn_keys.discard(None)
        work_key = ol_work_id(record) or (f"otl:{record.get('_otl_id')}" if record.get("_otl_id") else None)
        identity = next(iter(sorted(isbn_keys)), None) or work_key or canonical_text(str(record.get("title")))
        if identity in all_seen_keys:
            continue
        all_seen_keys.add(identity)
        scores = []
        for category in categories:
            score, matched, scope_match = score_category(record, category, scope_ids.get(category["id"], set()))
            scores.append((score, category, matched, scope_match))
        scores.sort(key=lambda item: (-item[0], item[1]["id"]))
        if not scores or scores[0][0] <= 0:
            continue
        best_score, best_category, best_matched, best_scope = scores[0]
        category_hints = source_category_hints(record, category_ids)
        # A source query is only a discovery hint; relevant title/subject evidence must still be present.
        allowed = {item[1]["id"] for item in scores if item[0] >= max(0.06, best_score * 0.42)}
        if record.get("_metadata_source") == "open_textbook_library" and best_scope:
            allowed |= {item[1]["id"] for item in scores if item[3] and item[0] >= 0.08}
        allowed |= {hint for hint in category_hints if scores[[x[1]["id"] for x in scores].index(hint)][0] >= 0.08}
        if not allowed:
            allowed = {best_category["id"]}
        for score, category, matched, scope_match in scores:
            if category["id"] not in allowed:
                continue
            candidate_category_counts[category["id"]] += 1
            by_category[category["id"]].append((score, record, matched, scope_match))

    selected: dict[str, list[dict[str, Any]]] = {key: [] for key in category_ids}
    all_textbook_records: list[dict[str, Any]] = []
    for category in categories:
        category_id = category["id"]
        ranked = by_category[category_id]
        ranked.sort(key=lambda item: (-item[0], -len(item[2]), str(item[1].get("title") or "").casefold()))
        per_category_seen: set[str] = set()
        for _score, record, _matched, _scope in ranked:
            identity = ol_work_id(record) or (f"otl:{record.get('_otl_id')}" if record.get("_otl_id") else canonical_text(str(record.get("title"))))
            if identity in per_category_seen:
                continue
            per_category_seen.add(identity)
            # Keep the full discovery catalog but only select OTL records or explicit textbook classifications.
            textual_match, matched_topics, scope_match = score_category(record, category, scope_ids.get(category_id, set()))
            out = build_book(record, category, textual_match, matched_topics, scope_match, 0, weights)
            if out["selection"]["selected"]:
                selected[category_id].append(out)
            all_textbook_records.append(out)
        selected[category_id].sort(key=lambda row: (-(row["metrics"]["composite_score"] or 0), -(row["metrics"]["relevance_score"] or 0), row["title"].casefold()))
        for rank, row in enumerate(selected[category_id], 1):
            row["selection"]["priority_rank"] = rank
        selected_category_counts[category_id] = len(selected[category_id])

    # Reconcile cross-category duplicates to one primary selection while retaining secondary tags.
    primary_by_id: dict[str, dict[str, Any]] = {}
    for category_id, rows in selected.items():
        for row in rows:
            key = row["book_metadata"].get("canonical_work_id") or row["book_metadata"].get("isbn13") or row["book_metadata"].get("isbn10")
            current = primary_by_id.get(str(key))
            if current is None:
                primary_by_id[str(key)] = row
            else:
                current["classification"]["secondary_categories"].append(category_id)
                current["book_metadata"].setdefault("related_editions", [])
                edition_facts = {
                    "title": row["title"], "isbn10": row["book_metadata"].get("isbn10"),
                    "isbn13": row["book_metadata"].get("isbn13"), "edition": row["book_metadata"].get("edition"),
                    "publication_year": row.get("publication_year"),
                    "open_library_edition_ids": row["book_metadata"].get("open_library_edition_ids", []),
                    "source_id": row.get("publication_id"),
                }
                existing_edition_ids = {
                    (item.get("isbn10"), item.get("isbn13"), item.get("title"))
                    for item in current["book_metadata"]["related_editions"]
                }
                edition_key = (edition_facts["isbn10"], edition_facts["isbn13"], edition_facts["title"])
                if edition_key not in existing_edition_ids and edition_key != (
                    current["book_metadata"].get("isbn10"), current["book_metadata"].get("isbn13"), current.get("title")
                ):
                    current["book_metadata"]["related_editions"].append(edition_facts)
                old_category = current["classification"]["primary_category"]
                new_score = row["metrics"].get("relevance_score") or 0
                old_score = current["metrics"].get("relevance_score") or 0
                if new_score > old_score:
                    old_edition = {
                        "title": current["title"], "isbn10": current["book_metadata"].get("isbn10"),
                        "isbn13": current["book_metadata"].get("isbn13"), "edition": current["book_metadata"].get("edition"),
                        "publication_year": current.get("publication_year"),
                        "open_library_edition_ids": current["book_metadata"].get("open_library_edition_ids", []),
                        "source_id": current.get("publication_id"),
                    }
                    row["classification"]["secondary_categories"] = list(dict.fromkeys(
                        current["classification"].get("secondary_categories", []) + [old_category]
                    ))
                    row["book_metadata"]["related_editions"] = [old_edition, *current["book_metadata"]["related_editions"]]
                    primary_by_id[str(key)] = row
    unique_selected = list(primary_by_id.values())
    unique_selected.sort(key=lambda row: (row["classification"]["primary_category"], row["selection"]["priority_rank"] or 10**9, row["title"].casefold()))
    all_textbook_records.sort(key=lambda row: (row["classification"]["primary_category"], not row["selection"]["selected"], -(row["metrics"]["relevance_score"] or 0), row["title"].casefold()))

    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_jsonl(OUTPUT / "textbooks.jsonl", unique_selected)
    write_json_array(OUTPUT / "textbooks.json", unique_selected)
    write_jsonl(OUTPUT / "discovery_candidates.jsonl", all_textbook_records)
    editions: dict[str, dict[str, Any]] = {}
    for row in unique_selected:
        group = row["book_metadata"]["canonical_work_id"]
        value = editions.setdefault(group, {"canonical_work_id": group, "title": row["title"], "authors": row["authors"], "editions": []})
        edition_values = [{
            "isbn10": row["book_metadata"]["isbn10"], "isbn13": row["book_metadata"]["isbn13"],
            "edition": row["book_metadata"]["edition"], "publication_year": row["publication_year"],
            "open_library_edition_ids": row["book_metadata"]["open_library_edition_ids"],
        }, *row["book_metadata"].get("related_editions", [])]
        value["editions"].extend(edition_values)
    for value in editions.values():
        deduped = {}
        for edition in value["editions"]:
            key = json.dumps(edition, sort_keys=True, ensure_ascii=False)
            deduped[key] = edition
        value["editions"] = list(deduped.values())
    write_json(OUTPUT / "textbook_editions.json", list(editions.values()))
    priority = {}
    for category in categories:
        rows = selected[category["id"]]
        levels = defaultdict(list)
        for row in rows:
            row_levels = row["book_metadata"].get("educational_levels") or ["level_unspecified"]
            for level in row_levels:
                if len(levels[level]) < 25:
                    levels[level].append(row)
        priority[category["id"]] = {"category_name": category["name"], "educational_levels": dict(levels)}
    write_json(OUTPUT / "priority_textbooks.json", priority)

    source_counts = Counter()
    for record in candidates:
        source_counts["open_textbook_library" if record.get("_metadata_source") == "open_textbook_library" else "open_library"] += 1
    estimated = sum(int(row["access"]["estimated_size_bytes"] or 0) for row in unique_selected)
    quality = {
        "catalog_candidate_count": len(all_textbook_records),
        "selected_textbook_count": len(unique_selected),
        "with_title": sum(bool(row.get("title")) for row in unique_selected),
        "with_stable_identifier": sum(bool(row.get("publication_id") or row["identifiers"].get("isbn")) for row in unique_selected),
        "with_isbn": sum(bool(row["identifiers"].get("isbn")) for row in unique_selected),
        "valid_isbn13_checksum": sum(row["book_metadata"].get("isbn13_checksum_valid") is True for row in unique_selected),
        "with_description": sum(bool(row["book_metadata"].get("description")) for row in unique_selected),
        "with_cover_reference": sum(bool(row["book_metadata"].get("cover_image_reference")) for row in unique_selected),
        "with_known_license": sum(bool(row["access"].get("license")) for row in unique_selected),
        "with_authorized_location": sum(bool(row["access"].get("authorized_locations")) for row in unique_selected),
        "with_measured_file_size": 0,
        "full_text_downloads": 0,
    }
    summary = {
        "manifest_version": "textbooks_v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_record_counts": dict(source_counts),
        "candidate_records_by_category": dict(candidate_category_counts),
        "selected_textbooks_by_category": dict(selected_category_counts),
        "unique_selected_textbooks": len(unique_selected),
        "unique_work_groups": len(editions),
        "estimated_storage_bytes": estimated,
        "estimated_storage_basis": "20,000,000 bytes per book planning estimate; no documents downloaded and no actual file sizes known",
        "metadata_quality": quality,
        "classification_note": "Open Textbook Library membership is explicit textbook evidence. Open Library search hits are not treated as verified textbooks unless their returned source subject metadata contains textbook terminology.",
        "adoption_note": "Reviewer institution names and review scores are retained as review evidence, not university adoption evidence.",
    }
    write_json(OUTPUT / "summary.json", summary)
    write_json(OUTPUT / "quality_report.json", quality)
    write_json(CHECKPOINT, {
        "pipeline": "textbooks_v1", "completed_at": summary["generated_at"],
        "sources": {"open_textbook_library": sorted(path.name for path in OTL_ROOT.glob("*.jsonl")), "open_library": sorted(path.name for path in OL_ROOT.glob("*.jsonl"))},
        "candidate_count": len(all_textbook_records), "selected_count": len(unique_selected),
        "checkpoint_status": "complete", "full_text_downloads": 0,
    })
    return summary


if __name__ == "__main__":
    print(json.dumps(process(), indent=2, ensure_ascii=False))
