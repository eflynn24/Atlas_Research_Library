from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from ..metadata.normalize import Publication
from .base import SearchRequest, SourceAdapter


class OpenAlexAdapter(SourceAdapter):
    name = "openalex"
    default_url = "https://api.openalex.org/works"

    def search(self, request: SearchRequest) -> Iterable[Publication]:
        params: dict[str, Any] = {
            "search": request.query,
            "per-page": request.per_page,
            "cursor": request.cursor,
        }
        filters = []
        if request.from_date:
            filters.append(f"from_publication_date:{request.from_date}")
        if request.to_date:
            filters.append(f"to_publication_date:{request.to_date}")
        if filters:
            params["filter"] = ",".join(filters)
        if self.config.get("mailto"):
            params["mailto"] = self.config["mailto"]
        payload = self.client.get_json(self.config.get("url", self.default_url), params)
        return [self.parse_record(record) for record in payload.get("results", [])]

    @staticmethod
    def parse_record(record: dict[str, Any]) -> Publication:
        location = record.get("best_oa_location") or record.get("primary_location") or {}
        source = location.get("source") or {}
        open_access = record.get("open_access") or {}
        topics = [topic for topic in record.get("topics", []) if topic.get("display_name")]
        concepts = [concept.get("display_name", "") for concept in record.get("concepts", []) if concept.get("display_name")]
        abstract_index = record.get("abstract_inverted_index") or {}
        abstract_words_by_position = {
            position: word
            for word, positions in abstract_index.items()
            for position in positions
        }
        abstract_words = [abstract_words_by_position[position] for position in sorted(abstract_words_by_position)]
        abstract = " ".join(abstract_words) if abstract_words else record.get("abstract")
        oa_locations = [
            item for item in record.get("locations", [])
            if item.get("is_oa") and ((item.get("landing_page_url")) or (item.get("pdf_url")))
        ]
        if not oa_locations and open_access.get("is_oa"):
            oa_locations = [location]
        open_access_urls = list(dict.fromkeys(
            url
            for item in oa_locations
            for url in (item.get("pdf_url"), item.get("landing_page_url"))
            if url
        ))
        source_id = str(record.get("id", "")).rstrip("/").rsplit("/", 1)[-1]
        ids = record.get("ids") or {}
        arxiv_id = ids.get("arxiv")
        if not arxiv_id:
            for item in record.get("locations", []):
                landing = item.get("landing_page_url") or ""
                if "arxiv.org/abs/" in landing:
                    arxiv_id = landing.split("arxiv.org/abs/", 1)[1].split("?", 1)[0]
                    break
        authors = [
            authorship.get("author", {}).get("display_name")
            for authorship in record.get("authorships", [])
            if authorship.get("author", {}).get("display_name")
        ]
        primary_topic = record.get("primary_topic") or {}
        primary_topic_id = (primary_topic.get("id") or "").rstrip("/").rsplit("/", 1)[-1] or None
        topic_records = [
            {
                "id": (topic.get("id") or "").rstrip("/").rsplit("/", 1)[-1],
                "display_name": topic.get("display_name"),
                "score": topic.get("score"),
                "field_id": ((topic.get("field") or {}).get("id") or "").rstrip("/").rsplit("/", 1)[-1] or None,
                "field": (topic.get("field") or {}).get("display_name"),
                "subfield_id": ((topic.get("subfield") or {}).get("id") or "").rstrip("/").rsplit("/", 1)[-1] or None,
                "subfield": (topic.get("subfield") or {}).get("display_name"),
            }
            for topic in topics
        ]
        keyword_names = [
            keyword.get("display_name")
            for keyword in record.get("keywords", [])
            if keyword.get("display_name")
        ]
        identifiers: dict[str, str] = {"openalex": source_id} if source_id else {}
        if arxiv_id:
            identifiers["arxiv"] = str(arxiv_id).removeprefix("https://arxiv.org/abs/")
        if ids.get("pmid"):
            identifiers["pmid"] = str(ids["pmid"]).rsplit("/", 1)[-1]
        if ids.get("doi"):
            identifiers["doi"] = str(ids["doi"])
        license_value = location.get("license")
        if isinstance(license_value, dict):
            license_value = license_value.get("id") or license_value.get("display_name")
        return Publication(
            title=record.get("title") or "Untitled",
            abstract=abstract,
            publication_date=record.get("publication_date"),
            publication_type=record.get("type"),
            doi=record.get("doi"),
            source_ids=identifiers,
            disciplines=tuple(dict.fromkeys((*[topic.get("display_name", "") for topic in topics], *concepts))),
            authors=tuple(authors),
            venue=source.get("display_name"),
            keywords=tuple(keyword_names),
            openalex_topics=tuple(topic_records),
            citation_count=int(record["cited_by_count"]) if record.get("cited_by_count") is not None else None,
            normalized_citation_percentile=(
                (record.get("citation_normalized_percentile") or {}).get("value")
                if isinstance(record.get("citation_normalized_percentile"), dict)
                else None
            ),
            is_open_access=bool(open_access.get("is_oa")) if "is_oa" in open_access else None,
            license=str(license_value) if license_value else None,
            open_access_urls=tuple(open_access_urls),
            metadata_sources=("openalex",),
            retrieved_at=datetime.now(timezone.utc).isoformat(),
            metadata={
                "openalex_id": record.get("id"),
                "type_crossref": record.get("type_crossref"),
                "primary_topic_id": primary_topic_id,
                "primary_topic_name": primary_topic.get("display_name"),
                "retracted": record.get("is_retracted"),
                "referenced_works": record.get("referenced_works"),
                "openalex_updated_date": record.get("updated_date"),
            },
        )
