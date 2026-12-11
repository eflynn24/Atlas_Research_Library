from __future__ import annotations

from typing import Any, Iterable
from xml.etree import ElementTree

from ..metadata.normalize import Publication
from .base import SearchRequest, SourceAdapter


class PubMedAdapter(SourceAdapter):
    name = "pubmed"
    search_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
    summary_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"

    def search(self, request: SearchRequest) -> Iterable[Publication]:
        search_xml = self.client.get_bytes(
            self.config.get("search_url", self.search_url),
            {"db": "pubmed", "term": request.query, "retmax": request.per_page, "retmode": "xml"},
        )
        search_root = ElementTree.fromstring(search_xml)
        ids = [node.text for node in search_root.findall(".//Id") if node.text]
        if not ids:
            return []
        summary_xml = self.client.get_bytes(
            self.config.get("summary_url", self.summary_url),
            {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"},
        )
        root = ElementTree.fromstring(summary_xml)
        return [self.parse_item(item) for item in root.findall(".//DocSum")]

    @staticmethod
    def parse_item(item: ElementTree.Element) -> Publication:
        values = {
            node.attrib.get("Name", ""): node.text or ""
            for node in item.findall("Item")
        }
        pubmed_id = item.findtext("Id") or ""
        return Publication(
            title=values.get("Title") or "Untitled",
            publication_date=values.get("PubDate") or None,
            publication_type="journal-article",
            source_ids={"pubmed": pubmed_id} if pubmed_id else {},
            disciplines=("psychology", "neuroscience"),
            metadata={"journal": values.get("FullJournalName"), "source": "pubmed"},
        )
