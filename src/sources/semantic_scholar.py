from __future__ import annotations

from typing import Any, Iterable

from ..metadata.normalize import Publication
from .base import SearchRequest, SourceAdapter, first_text


class SemanticScholarAdapter(SourceAdapter):
    name = "semantic_scholar"
    default_url = "https://api.semanticscholar.org/graph/v1/paper/search"

    def search(self, request: SearchRequest) -> Iterable[Publication]:
        fields = "title,abstract,year,externalIds,citationCount,influentialCitationCount,openAccessPdf,publicationTypes"
        payload = self.client.get_json(
            self.config.get("url", self.default_url),
            {"query": request.query, "limit": request.per_page, "offset": 0, "fields": fields},
        )
        return [self.parse_record(record) for record in payload.get("data", [])]

    @staticmethod
    def parse_record(record: dict[str, Any]) -> Publication:
        external_ids = record.get("externalIds") or {}
        oa = record.get("openAccessPdf") or {}
        return Publication(
            title=record.get("title") or "Untitled",
            abstract=record.get("abstract"),
            publication_date=str(record["year"]) if record.get("year") else None,
            publication_type=first_text(record.get("publicationTypes")),
            doi=external_ids.get("DOI"),
            source_ids={"semantic_scholar": str(record.get("paperId"))} if record.get("paperId") else {},
            citation_count=int(record.get("citationCount") or 0),
            influential_citation_count=int(record.get("influentialCitationCount") or 0),
            is_open_access=bool(oa.get("url")) if oa else None,
            open_access_urls=(oa["url"],) if oa.get("url") else (),
        )
