from __future__ import annotations

import json
from tempfile import TemporaryDirectory
import unittest

from src.config import LibraryConfig
from src.manifest.export import write_manifest
from src.metadata.normalize import Publication
from src.selection.optimize import select_publications


class ManifestTests(unittest.TestCase):
    def test_manifest_marks_records_not_acquired(self) -> None:
        result = select_publications(
            [Publication(title="A paper", disciplines=("computer science",), is_open_access=True)],
            LibraryConfig(),
        )
        with TemporaryDirectory() as directory:
            path = f"{directory}/manifest.jsonl"
            self.assertEqual(write_manifest(path, result), 1)
            with open(path, encoding="utf-8") as handle:
                record = json.loads(handle.readline())
            self.assertEqual(record["access"]["download_status"], "not_downloaded")
            self.assertEqual(record["selection"]["selected"], True)


if __name__ == "__main__":
    unittest.main()
