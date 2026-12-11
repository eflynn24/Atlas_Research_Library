from __future__ import annotations

from typing import Iterable, Any

from ..metadata.normalize import Publication
from .base import SourceAdapter


class UnpaywallAdapter(SourceAdapter):
    """DOI enrichment adapter; it never downloads the returned document."""

    name = "unpaywall"
    default_url = "https://api.unpaywall.org/v2"

    def search(self, request: Any) -> Iterable[Publication]:
        raise ValueError("Unpaywall is an enrichment source; call enrich(publication) instead")

    def enrich(self, publication: Publication) -> Publication:
        if not publication.doi:
            return publication
        email = self.config.get("email")
        if not email:
            raise ValueError("Unpaywall requires an email address in source configuration")
        payload = self.client.get_json(
            f"{self.config.get('url', self.default_url).rstrip('/')}/{publication.doi}",
            {"email": email},
        )
        locations = payload.get("oa_locations") or []
        urls = tuple(
            location.get("url_for_pdf") or location.get("url")
            for location in locations
            if location.get("url_for_pdf") or location.get("url")
        )
        return publication.merge(
            Publication(
                title=publication.title,
                doi=publication.doi,
                source_ids={"unpaywall": publication.doi},
                is_open_access=bool(payload.get("is_oa")),
                open_access_urls=urls,
                metadata={"unpaywall": {"oa_status": payload.get("oa_status"), "host_type": payload.get("host_type")}},
            )
        )
