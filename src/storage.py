from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
from typing import Iterator

from .metadata.normalize import Publication


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS publications (
    canonical_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    abstract TEXT,
    publication_date TEXT,
    publication_type TEXT,
    doi TEXT UNIQUE,
    source_ids_json TEXT NOT NULL,
    disciplines_json TEXT NOT NULL,
    citation_count INTEGER,
    influential_citation_count INTEGER,
    is_open_access INTEGER,
    open_access_urls_json TEXT NOT NULL,
    estimated_document_bytes INTEGER,
    metadata_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS publication_sources (
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    canonical_id TEXT NOT NULL REFERENCES publications(canonical_id) ON DELETE CASCADE,
    PRIMARY KEY (source, source_id)
);

CREATE INDEX IF NOT EXISTS idx_publications_doi ON publications(doi);
CREATE INDEX IF NOT EXISTS idx_publication_sources_canonical ON publication_sources(canonical_id);
"""


class LibraryStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(SCHEMA)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "LibraryStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _find_existing_id(self, publication: Publication) -> str | None:
        if publication.doi:
            row = self.connection.execute(
                "SELECT canonical_id FROM publications WHERE doi = ?",
                (publication.doi,),
            ).fetchone()
            if row:
                return str(row[0])
        for source, source_id in publication.source_ids.items():
            row = self.connection.execute(
                "SELECT canonical_id FROM publication_sources WHERE source = ? AND source_id = ?",
                (source, source_id),
            ).fetchone()
            if row:
                return str(row[0])
        return None

    @staticmethod
    def _row_to_publication(row: sqlite3.Row) -> Publication:
        return Publication(
            canonical_id=str(row["canonical_id"]),
            title=str(row["title"]),
            abstract=row["abstract"],
            publication_date=row["publication_date"],
            publication_type=row["publication_type"],
            doi=row["doi"],
            source_ids=json.loads(row["source_ids_json"]),
            disciplines=tuple(json.loads(row["disciplines_json"])),
            citation_count=int(row["citation_count"]) if row["citation_count"] is not None else None,
            influential_citation_count=int(row["influential_citation_count"]) if row["influential_citation_count"] is not None else None,
            is_open_access=None if row["is_open_access"] is None else bool(row["is_open_access"]),
            open_access_urls=tuple(json.loads(row["open_access_urls_json"])),
            estimated_document_bytes=row["estimated_document_bytes"],
            metadata=json.loads(row["metadata_json"]),
        )

    def _upsert(self, publication: Publication, *, commit: bool) -> Publication:
        existing_id = self._find_existing_id(publication)
        if existing_id:
            row = self.connection.execute(
                "SELECT * FROM publications WHERE canonical_id = ?",
                (existing_id,),
            ).fetchone()
            assert row is not None
            publication = self._row_to_publication(row).merge(publication)
        self.connection.execute(
            """INSERT INTO publications (
                canonical_id, title, abstract, publication_date, publication_type,
                doi, source_ids_json, disciplines_json, citation_count,
                influential_citation_count, is_open_access, open_access_urls_json,
                estimated_document_bytes, metadata_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(canonical_id) DO UPDATE SET
                title = excluded.title,
                abstract = excluded.abstract,
                publication_date = excluded.publication_date,
                publication_type = excluded.publication_type,
                doi = excluded.doi,
                source_ids_json = excluded.source_ids_json,
                disciplines_json = excluded.disciplines_json,
                citation_count = excluded.citation_count,
                influential_citation_count = excluded.influential_citation_count,
                is_open_access = excluded.is_open_access,
                open_access_urls_json = excluded.open_access_urls_json,
                estimated_document_bytes = excluded.estimated_document_bytes,
                metadata_json = excluded.metadata_json""",
            (
                publication.canonical_id,
                publication.title,
                publication.abstract,
                publication.publication_date,
                publication.publication_type,
                publication.doi,
                json.dumps(dict(publication.source_ids), sort_keys=True),
                json.dumps(list(publication.disciplines)),
                publication.citation_count,
                publication.influential_citation_count,
                None if publication.is_open_access is None else int(publication.is_open_access),
                json.dumps(list(publication.open_access_urls)),
                publication.estimated_document_bytes,
                json.dumps(dict(publication.metadata), sort_keys=True),
            ),
        )
        for source, source_id in publication.source_ids.items():
            self.connection.execute(
                """INSERT INTO publication_sources (source, source_id, canonical_id)
                   VALUES (?, ?, ?)
                   ON CONFLICT(source, source_id) DO UPDATE SET canonical_id = excluded.canonical_id""",
                (source, source_id, publication.canonical_id),
            )
        if commit:
            self.connection.commit()
        return publication

    def upsert(self, publication: Publication) -> Publication:
        return self._upsert(publication, commit=True)

    def upsert_many(self, publications: Iterator[Publication], *, batch_size: int = 1000) -> int:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        count = 0
        batch_count = 0
        self.connection.execute("BEGIN")
        try:
            for publication in publications:
                self._upsert(publication, commit=False)
                count += 1
                batch_count += 1
                if batch_count >= batch_size:
                    self.connection.commit()
                    self.connection.execute("BEGIN")
                    batch_count = 0
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise
        return count

    def iter_publications(self) -> Iterator[Publication]:
        rows = self.connection.execute("SELECT * FROM publications ORDER BY canonical_id")
        for row in rows:
            yield self._row_to_publication(row)

    def get(self, canonical_id: str) -> Publication | None:
        row = self.connection.execute(
            "SELECT * FROM publications WHERE canonical_id = ?",
            (canonical_id,),
        ).fetchone()
        return self._row_to_publication(row) if row else None

    def count(self) -> int:
        row = self.connection.execute("SELECT COUNT(*) FROM publications").fetchone()
        return int(row[0])
