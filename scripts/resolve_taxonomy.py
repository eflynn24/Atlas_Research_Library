from __future__ import annotations

from datetime import datetime, timezone
from difflib import SequenceMatcher
from html import unescape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import time
from typing import Any

import httpx
import yaml


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
DATA = ROOT / "data"
TOPICS_URL = "https://api.openalex.org/topics"
ARXIV_TAXONOMY_URL = "https://arxiv.org/category_taxonomy"
PAGE_SIZE = 200
STOPWORDS = {"and", "or", "of", "the", "in", "for", "with", "to", "a", "an", "systems", "methods", "applications"}

FINAL_TARGETS = {
    "cs_software": 416_666,
    "ai_ml": 333_333,
    "systems_networking_security": 333_333,
    "statistics_data_science": 250_000,
    "mathematics_optimization": 250_000,
    "embedded_firmware": 166_666,
    "psychology_neuroscience": 166_666,
    "robotics_autonomy": 166_666,
    "mechanical_cad": 83_333,
    "technical_books": 12_500,
}


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected a YAML mapping in {path}")
    return data


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _normalize(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def _tokens(text: str) -> set[str]:
    return {token for token in _normalize(text).split() if token not in STOPWORDS and len(token) > 1}


def _confidence(query: str, candidate: str) -> float:
    normalized_query = _normalize(query)
    normalized_candidate = _normalize(candidate)
    if normalized_query and normalized_query in normalized_candidate:
        return 1.0
    query_tokens = _tokens(query)
    candidate_tokens = _tokens(candidate)
    if not query_tokens or not candidate_tokens:
        return 0.0
    intersection = len(query_tokens & candidate_tokens)
    containment = intersection / len(query_tokens)
    jaccard = intersection / len(query_tokens | candidate_tokens)
    sequence = SequenceMatcher(None, normalized_query, normalized_candidate).ratio()
    return round(0.55 * containment + 0.25 * jaccard + 0.20 * sequence, 4)


class TextCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data.strip())


def fetch_openalex_topics(client: httpx.Client) -> tuple[list[dict[str, Any]], str]:
    raw_path = DATA / "raw_metadata" / "openalex_topics.jsonl"
    checkpoint_path = DATA / "checkpoints" / "openalex_topics.json"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint = json.loads(checkpoint_path.read_text("utf-8")) if checkpoint_path.exists() else {"cursor": "*"}
    cursor = checkpoint.get("cursor", "*")
    if cursor:
        with raw_path.open("a", encoding="utf-8") as raw:
            while cursor:
                response = client.get(TOPICS_URL, params={"per-page": PAGE_SIZE, "cursor": cursor})
                response.raise_for_status()
                payload = response.json()
                page = payload.get("results", [])
                for topic in page:
                    raw.write(json.dumps(topic, ensure_ascii=False) + "\n")
                raw.flush()
                cursor = (payload.get("meta") or {}).get("next_cursor")
                checkpoint = {
                    "cursor": cursor,
                    "pages_completed": int(checkpoint.get("pages_completed", 0)) + 1,
                    "topics_seen": int(checkpoint.get("topics_seen", 0)) + len(page),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                _write_json(checkpoint_path, checkpoint)
                if not page:
                    break
                time.sleep(0.15)

    topics_by_id: dict[str, dict[str, Any]] = {}
    if raw_path.exists():
        with raw_path.open("r", encoding="utf-8") as raw:
            for line in raw:
                if line.strip():
                    topic = json.loads(line)
                    topics_by_id[topic["id"]] = topic
    return list(topics_by_id.values()), str(raw_path.relative_to(ROOT))


def fetch_arxiv_categories(client: httpx.Client) -> tuple[list[dict[str, str]], str]:
    response = client.get(ARXIV_TAXONOMY_URL)
    response.raise_for_status()
    parser = TextCollector()
    parser.feed(response.text)
    text = unescape("\n".join(parser.parts))
    category_pattern = re.compile(
        r"(?P<name>[A-Za-z][A-Za-z0-9 ,/&()'’.-]{1,100}?)\s*\((?P<code>[a-z][a-z0-9-]*\.[A-Za-z0-9.-]+)\)"
    )
    categories_by_code: dict[str, dict[str, str]] = {}
    for match in category_pattern.finditer(text):
        code = match.group("code").strip()
        name = " ".join(match.group("name").split())
        categories_by_code[code] = {"id": code, "name": name}
    if not categories_by_code:
        raise RuntimeError("Could not parse official arXiv category identifiers")
    path = DATA / "raw_metadata" / "arxiv_categories.json"
    _write_json(path, {"source_url": ARXIV_TAXONOMY_URL, "retrieved_at": datetime.now(timezone.utc).isoformat(), "categories": list(categories_by_code.values())})
    return list(categories_by_code.values()), str(path.relative_to(ROOT))


def map_entities(query: str, entities: list[dict[str, Any]], *, name_key: str = "display_name", limit: int = 3) -> list[dict[str, Any]]:
    candidates = []
    for entity in entities:
        name = str(entity.get(name_key, ""))
        keywords_value = entity.get("keywords", [])
        keywords = [str(item.get("display_name", "")) if isinstance(item, dict) else str(item) for item in keywords_value]
        description = str(entity.get("description", ""))
        score = max((_confidence(query, name), *(_confidence(query, item) for item in keywords)))
        if description:
            score = max(score, min(0.92, _confidence(query, description)))
        if score >= 0.28:
            candidates.append((score, entity))
    candidates.sort(key=lambda row: (-row[0], str(row[1].get(name_key, ""))))
    mapped = []
    for score, entity in candidates[:limit]:
        mapped.append({
            "id": entity.get("id"),
            "name": entity.get(name_key),
            "confidence": score,
            "match_status": "strong" if score >= 0.70 else "candidate",
            "field": entity.get("field"),
            "subfield": entity.get("subfield"),
            "domain": entity.get("domain"),
            "works_count": entity.get("works_count"),
        })
    return mapped


def build_taxonomy() -> dict[str, Any]:
    subjects = _load_yaml(CONFIG / "subjects.yaml").get("disciplines", [])
    subtopics = _load_yaml(CONFIG / "subtopics.yaml")
    storage = _load_yaml(CONFIG / "storage_limits.yaml")
    ranking = _load_yaml(CONFIG / "ranking_weights.yaml")
    venues = _load_yaml(CONFIG / "priority_venues.yaml").get("venues", [])
    started_at = datetime.now(timezone.utc).isoformat()
    timeout = httpx.Timeout(45.0, connect=20.0)
    headers = {"User-Agent": "Research-Library/0.1 (metadata taxonomy resolver)"}
    mailto = __import__("os").environ.get("OPENALEX_MAILTO")
    params = {"mailto": mailto} if mailto else {}
    with httpx.Client(timeout=timeout, headers=headers, params=params, follow_redirects=True) as client:
        openalex_topics, openalex_raw_path = fetch_openalex_topics(client)
        arxiv_categories, arxiv_raw_path = fetch_arxiv_categories(client)

    categories = []
    for subject in subjects:
        category_name = subject["name"]
        category_id = subject["id"]
        topic_entries = []
        for subtopic_name in subtopics.get(category_name, []):
            topic_entries.append({
                "name": subtopic_name,
                "openalex_topics": map_entities(subtopic_name, openalex_topics),
                "arxiv_categories": map_entities(subtopic_name, arxiv_categories, name_key="name", limit=3),
            })
        category_topics = [
            topic for entry in topic_entries for topic in entry["openalex_topics"]
            if topic["match_status"] == "strong"
        ]
        fields = {json.dumps(topic["field"], sort_keys=True): topic["field"] for topic in category_topics if topic.get("field")}
        subfields = {json.dumps(topic["subfield"], sort_keys=True): topic["subfield"] for topic in category_topics if topic.get("subfield")}
        venue_seed = next((item.get("names", []) for item in venues if item.get("category") == category_name), [])
        categories.append({
            "id": category_id,
            "name": category_name,
            "storage_quota_tb": float(subject.get("quota_tb", 0)),
            "pilot_target_publications": 1000,
            "final_target_publications": FINAL_TARGETS.get(category_id, 0),
            "estimated_document_bytes": int(storage.get("estimated_book_bytes", 20_000_000)) if category_id == "technical_books" else int(storage.get("default_estimated_article_bytes", 3_000_000)),
            "aliases": subject.get("aliases", []),
            "openalex_fields": list(fields.values()),
            "openalex_subfields": list(subfields.values()),
            "subtopics": topic_entries,
            "priority_venue_seeds": venue_seed,
        })

    return {
        "schema_version": "1.0.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "configuration_sources": {
            "subjects": "config/subjects.yaml",
            "subtopics": "config/subtopics.yaml",
            "storage_limits": "config/storage_limits.yaml",
            "ranking_weights": "config/ranking_weights.yaml",
            "priority_venues": "config/priority_venues.yaml",
        },
        "source_taxonomies": {
            "openalex": {
                "taxonomy_endpoint": TOPICS_URL,
                "topic_count_retrieved": len(openalex_topics),
                "raw_snapshot": openalex_raw_path,
                "field_ids_and_subfield_ids": "Copied from each OpenAlex topic entity's field/subfield objects; no IDs are synthesized.",
            },
            "arxiv": {
                "taxonomy_url": ARXIV_TAXONOMY_URL,
                "category_count_retrieved": len(arxiv_categories),
                "raw_snapshot": arxiv_raw_path,
            },
            "semantic_scholar": {"taxonomy_status": "not_resolved", "note": "Paper identifiers and citation relationships are source metadata, not a locally invented subject taxonomy."},
            "dblp": {"taxonomy_status": "venue_identifier_resolution_pending", "note": "Venue keys must be copied from DBLP venue search responses."},
            "crossref": {"taxonomy_status": "subject_terms_only", "note": "Crossref subject strings are preserved as source terms; no stable topic IDs are synthesized."},
            "pubmed": {"taxonomy_status": "mesh_resolution_pending", "note": "MeSH UIDs will be added only when returned by NCBI metadata."},
            "unpaywall": {"taxonomy_status": "not_applicable", "note": "Unpaywall supplies access locations and licenses, not a topic taxonomy."},
        },
        "collection_targets": {
            "pilot": {"batch": 1, "target_publications": 10_000, "target_per_category": 1000},
            "batches": [
                {"batch": 1, "name": "pilot", "target_publications": 10_000},
                {"batch": 2, "name": "initial_collection", "target_publications": 100_000},
                {"batch": 3, "name": "large_scale", "target_publications": 500_000},
                {"batch": 4, "name": "expanded", "target_publications": 1_000_000},
                {"batch": 5, "name": "final", "target_publications": 2_179_163},
            ],
            "final_total": 2_179_163,
            "final_total_includes_metadata_reserve": False,
            "article_size_scenarios_bytes": {"2MB": 2_000_000, "3MB": 3_000_000, "5MB": 5_000_000},
            "book_size_bytes": 20_000_000,
        },
        "ranking_weights": ranking.get("publication_scoring_weights", {}),
        "manifest_schema": {
            "id": "research-library-publication-v1",
            "required_fields": ["publication_id", "title", "authors", "publication_year", "publication_type", "venue", "identifiers", "classification", "metrics", "selection", "access", "provenance"],
            "identifier_fields": ["openalex", "doi", "semantic_scholar", "arxiv", "dblp", "pmid", "isbn"],
            "download_status_initial": "not_downloaded",
        },
        "categories": categories,
        "resolution_run": {"started_at": started_at, "completed_at": datetime.now(timezone.utc).isoformat()},
    }


if __name__ == "__main__":
    taxonomy = build_taxonomy()
    output = CONFIG / "taxonomy.json"
    _write_json(output, taxonomy)
    print(json.dumps({"output": str(output), "openalex_topics": taxonomy["source_taxonomies"]["openalex"]["topic_count_retrieved"], "arxiv_categories": taxonomy["source_taxonomies"]["arxiv"]["category_count_retrieved"], "categories": len(taxonomy["categories"])}))
