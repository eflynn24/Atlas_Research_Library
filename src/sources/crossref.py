from __future__ import annotations

from typing import Any, Iterable

from ..metadata.normalize import Publication
from .base import SearchRequest, SourceAdapter, first_text


class CrossrefAdapter(SourceAdapter):
    name = "crossref"
    default_url = "https://api.crossref.org/works"

    def search(self, request: SearchRequest) -> Iterable[Publication]:
        payload = self.client.get_json(
            self.config.get("url", self.default_url),
            {"query.bibliographic": request.query, "rows": request.per_page, "cursor": request.cursor or "*"},
        )
        return [self.parse_record(record) for record in payload.get("message", {}).get("items", [])]

    @staticmethod
    def parse_record(record: dict[str, Any]) -> Publication:
        date_parts = (record.get("published-print") or record.get("published-online") or {}).get("date-parts", [[]])[0]
        publication_date = "-".join(str(value).zfill(2) for value in date_parts) if date_parts else None
        urls = [link.get("URL") for link in record.get("link", []) if link.get("URL")]
        return Publication(
            title=first_text(record.get("title")) or "Untitled",
            publication_date=publication_date,
            publication_type=record.get("type"),
            doi=record.get("DOI"),
            source_ids={"crossref": str(record.get("DOI"))} if record.get("DOI") else {},
            citation_count=int(record.get("is-referenced-by-count") or 0),
            open_access_urls=tuple(urls),
            metadata={"publisher": record.get("publisher"), "container_title": first_text(record.get("container-title"))},
        )
