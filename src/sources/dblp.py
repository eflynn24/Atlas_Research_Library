from __future__ import annotations

from typing import Any, Iterable

from ..metadata.normalize import Publication
from .base import SearchRequest, SourceAdapter, first_text


class DblpAdapter(SourceAdapter):
    name = "dblp"
    default_url = "https://dblp.org/search/publ/api"

    def search(self, request: SearchRequest) -> Iterable[Publication]:
        payload = self.client.get_json(
            self.config.get("url", self.default_url),
            {"q": request.query, "h": request.per_page, "f": 0, "format": "json"},
        )
        hits = payload.get("result", {}).get("hits", {}).get("hit", [])
        return [self.parse_record(hit.get("info", {})) for hit in hits]

    @staticmethod
    def parse_record(record: dict[str, Any]) -> Publication:
        doi = record.get("doi")
        urls = [record["ee"]] if record.get("ee") else []
        return Publication(
            title=record.get("title") or "Untitled",
            publication_date=str(record.get("year")) if record.get("year") else None,
            publication_type=record.get("type"),
            doi=doi,
            source_ids={"dblp": str(record.get("key"))} if record.get("key") else {},
            disciplines=("computer science",),
            open_access_urls=tuple(urls),
            metadata={"venue": record.get("venue"), "authors": record.get("authors")},
        )
