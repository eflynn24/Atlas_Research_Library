from __future__ import annotations

import unittest
from xml.etree import ElementTree

from src.sources.openalex import OpenAlexAdapter
from src.sources.pubmed import PubMedAdapter


class SourceTests(unittest.TestCase):
    def test_openalex_parser_is_metadata_only(self) -> None:
        publication = OpenAlexAdapter.parse_record(
            {
                "id": "https://openalex.org/W123",
                "title": "  Retrieval  augmented generation ",
                "doi": "https://doi.org/10.1000/test",
                "publication_date": "2025-01-02",
                "type": "article",
                "cited_by_count": 42,
                "open_access": {"is_oa": True},
                "best_oa_location": {"pdf_url": "https://example.org/paper.pdf"},
                "topics": [{"display_name": "Computer Science"}],
                "abstract_inverted_index": {"works": [1], "Retrieval": [0]},
            }
        )
        self.assertEqual(publication.canonical_id, "doi:10.1000/test")
        self.assertEqual(publication.title, "Retrieval augmented generation")
        self.assertTrue(publication.is_open_access)
        self.assertEqual(publication.open_access_urls, ("https://example.org/paper.pdf",))
        self.assertNotIn("document_path", publication.to_dict())

    def test_pubmed_summary_parser_reads_item_text(self) -> None:
        item = ElementTree.fromstring(
            '<DocSum><Id>123</Id><Item Name="Title" Type="String">A neuroscience paper</Item>'
            '<Item Name="PubDate" Type="String">2024</Item></DocSum>'
        )
        publication = PubMedAdapter.parse_item(item)
        self.assertEqual(publication.title, "A neuroscience paper")
        self.assertEqual(publication.publication_date, "2024")
        self.assertEqual(publication.source_ids["pubmed"], "123")


if __name__ == "__main__":
    unittest.main()
