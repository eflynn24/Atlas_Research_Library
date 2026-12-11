from __future__ import annotations

from tempfile import TemporaryDirectory
import unittest

from src.metadata.normalize import Publication
from src.storage import LibraryStore


class StorageTests(unittest.TestCase):
    def test_deduplicates_doi_and_merges_source_enrichment(self) -> None:
        with TemporaryDirectory() as directory:
            with LibraryStore(f"{directory}/library.db") as store:
                store.upsert(
                    Publication(
                        title="A retrieval system",
                        doi="https://doi.org/10.1234/ABC",
                        source_ids={"openalex": "W1"},
                        disciplines=("computer science",),
                        citation_count=3,
                    )
                )
                store.upsert(
                    Publication(
                        title="A retrieval system",
                        doi="10.1234/abc",
                        source_ids={"crossref": "10.1234/abc"},
                        abstract="Enriched abstract",
                        citation_count=8,
                        is_open_access=True,
                    )
                )
                self.assertEqual(store.count(), 1)
                record = next(store.iter_publications())
                self.assertEqual(record.citation_count, 8)
                self.assertEqual(record.abstract, "Enriched abstract")
                self.assertEqual(set(record.source_ids), {"openalex", "crossref"})


if __name__ == "__main__":
    unittest.main()
