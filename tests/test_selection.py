from __future__ import annotations

import unittest

from src.config import LibraryConfig
from src.metadata.normalize import Publication
from src.selection.optimize import select_publications


class SelectionTests(unittest.TestCase):
    def test_multidiscipline_record_is_charged_once(self) -> None:
        config = LibraryConfig(
            total_storage_tb=0.00000003,
            quotas_tb={
                "Computer Science & Software Engineering": 0.00000002,
                "Artificial Intelligence & Machine Learning": 0.00000001,
                "Metadata, Search Indexes & Reserve": 0.0,
            },
            default_estimated_document_bytes=8,
        )
        publication = Publication(
            title="A small paper",
            disciplines=("computer science", "artificial intelligence"),
            citation_count=100,
        )
        result = select_publications([publication], config, current_year=2026)
        self.assertEqual(len(result.selected), 1)
        self.assertEqual(sum(result.usage_bytes.values()), 8)
        self.assertEqual(result.selected[0].allocation_category, "Computer Science & Software Engineering")

    def test_unknown_discipline_is_rejected(self) -> None:
        config = LibraryConfig()
        result = select_publications([Publication(title="Unknown", disciplines=("oceanography",))], config)
        self.assertEqual(result.selected, ())
        self.assertEqual(result.rejected[0].reason, "no_configured_discipline")


if __name__ == "__main__":
    unittest.main()
