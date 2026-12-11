from __future__ import annotations

from typing import Iterable
from xml.etree import ElementTree

from ..metadata.normalize import Publication
from .base import SearchRequest, SourceAdapter


class ArxivAdapter(SourceAdapter):
    name = "arxiv"
    default_url = "https://export.arxiv.org/api/query"
    atom = "http://www.w3.org/2005/Atom"

    def search(self, request: SearchRequest) -> Iterable[Publication]:
        body = self.client.get_bytes(
            self.config.get("url", self.default_url),
            {"search_query": f"all:{request.query}", "start": 0, "max_results": request.per_page},
        )
        root = ElementTree.fromstring(body)
        return [self.parse_entry(entry) for entry in root.findall(f"{{{self.atom}}}entry")]

    @classmethod
    def parse_entry(cls, entry: ElementTree.Element) -> Publication:
        def text(name: str) -> str | None:
            value = entry.findtext(f"{{{cls.atom}}}{name}")
            return value.strip() if value else None

        arxiv_url = text("id") or ""
        arxiv_id = arxiv_url.rsplit("/", 1)[-1]
        pdf_urls = [link.attrib["href"] for link in entry.findall(f"{{{cls.atom}}}link") if link.attrib.get("title") == "pdf"]
        categories = [node.attrib.get("term", "") for node in entry.findall(f"{{{cls.atom}}}category")]
        return Publication(
            title=text("title") or "Untitled",
            abstract=text("summary"),
            publication_date=(text("published") or "")[:10] or None,
            publication_type="preprint",
            doi=text("doi"),
            source_ids={"arxiv": arxiv_id} if arxiv_id else {},
            disciplines=tuple(categories),
            is_open_access=True,
            open_access_urls=tuple(pdf_urls or [arxiv_url]),
        )
