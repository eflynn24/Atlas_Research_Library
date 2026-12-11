from __future__ import annotations

from typing import Any, Iterable

from ..metadata.normalize import Publication
from .base import SearchRequest, SourceAdapter


class PublisherCatalogAdapter(SourceAdapter):
    """Contract for publisher/book-catalog integrations.

    Catalogs differ too much in authentication and schemas for a safe generic
    implementation. A publisher-specific adapter can subclass this contract and
    return ISBN-bearing Publication records without changing the pipeline.
    """

    name = "publisher_catalog"

    def search(self, request: SearchRequest) -> Iterable[Publication]:
        raise NotImplementedError("Implement a publisher catalog adapter for the target catalog API")

    @staticmethod
    def publication_from_book(*, title: str, isbn: str, publisher: str | None = None, year: str | None = None) -> Publication:
        return Publication(
            title=title,
            publication_date=year,
            publication_type="book",
            source_ids={"isbn": isbn},
            disciplines=("technical book",),
            metadata={"isbn": isbn, "publisher": publisher},
        )
