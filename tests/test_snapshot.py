from __future__ import annotations

import gzip
import json
from tempfile import TemporaryDirectory
import unittest

from src.metadata.ingest import iter_openalex_snapshot


class SnapshotTests(unittest.TestCase):
    def test_openalex_snapshot_streams_gzip_jsonl(self) -> None:
        record = {
            "id": "https://openalex.org/W9",
            "title": "Snapshot record",
            "publication_date": "2024-01-01",
            "concepts": [{"display_name": "Computer Science"}],
        }
        with TemporaryDirectory() as directory:
            path = f"{directory}/works.jsonl.gz"
            with gzip.open(path, "wt", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
            records = list(iter_openalex_snapshot(path))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].source_ids["openalex"], "W9")


if __name__ == "__main__":
    unittest.main()
