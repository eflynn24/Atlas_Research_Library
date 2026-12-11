from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from .config import load_config
from .manifest.export import write_manifest
from .metadata.ingest import iter_normalized_jsonl, iter_openalex_snapshot
from .selection.optimize import select_publications
from .sources import (
    ArxivAdapter,
    CrossrefAdapter,
    DblpAdapter,
    OpenAlexAdapter,
    PubMedAdapter,
    SearchRequest,
    SemanticScholarAdapter,
)
from .storage import LibraryStore


ADAPTERS = {
    "arxiv": ArxivAdapter,
    "crossref": CrossrefAdapter,
    "dblp": DblpAdapter,
    "openalex": OpenAlexAdapter,
    "pubmed": PubMedAdapter,
    "semantic_scholar": SemanticScholarAdapter,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="libgen", description="Metadata-first research library pipeline")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init-db", help="Create the local metadata database")
    init.add_argument("--db", default="data/library.db")

    collect = subparsers.add_parser("collect", help="Collect metadata only; never download full text")
    collect.add_argument("--source", choices=sorted(ADAPTERS), required=True)
    collect.add_argument("--query", required=True)
    collect.add_argument("--per-page", type=int, default=25)
    collect.add_argument("--cursor")
    collect.add_argument("--from-date")
    collect.add_argument("--to-date")
    collect.add_argument("--db", default="data/library.db")
    collect.add_argument("--config")

    snapshot = subparsers.add_parser("import-snapshot", help="Stream a metadata snapshot into SQLite")
    snapshot.add_argument("--source", choices=("openalex", "normalized"), default="openalex")
    snapshot.add_argument("--path", required=True)
    snapshot.add_argument("--db", default="data/library.db")
    snapshot.add_argument("--limit", type=int)

    select = subparsers.add_parser("select", help="Rank records against quotas and write a JSONL manifest")
    select.add_argument("--db", default="data/library.db")
    select.add_argument("--output", default="data/manifest.jsonl")
    select.add_argument("--config")
    select.add_argument("--max-items", type=int)

    prep = subparsers.add_parser("prepare-library", help="Build textbook manifests, canonical JSONL catalog and optional query index")

    textbooks = subparsers.add_parser("process-textbooks", help="Normalize and rank the downloaded textbook metadata snapshots")

    manifests = subparsers.add_parser("build-manifests", help="Regenerate final JSON and JSONL acquisition manifests")

    catalog = subparsers.add_parser("build-catalog", help="Build the canonical JSONL catalog and optional DuckDB query index")

    ui = subparsers.add_parser("ui", help="Launch the local digital library interface")
    ui.add_argument("--root", default="data", help="Metadata data directory (default: data)")
    ui.add_argument("--host", default="127.0.0.1", help="Bind address; defaults to localhost only")
    ui.add_argument("--port", type=int, default=8765)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "process-textbooks":
        from scripts.process_textbooks import process

        print(json.dumps(process(), ensure_ascii=False, indent=2))
        return 0
    if args.command == "build-manifests":
        from scripts.build_final_manifests import generate

        print(json.dumps(generate(), ensure_ascii=False, indent=2))
        return 0
    if args.command == "build-catalog":
        from scripts.build_catalog import generate_catalog

        print(json.dumps(generate_catalog(), ensure_ascii=False, indent=2))
        return 0
    if args.command == "prepare-library":
        from scripts.process_textbooks import process as process_textbooks
        from scripts.build_final_manifests import generate as build_manifests
        from scripts.build_catalog import generate_catalog

        result = {
            "textbooks": process_textbooks(),
            "manifests": build_manifests(),
            "catalog": generate_catalog(),
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "init-db":
        with LibraryStore(args.db):
            pass
        print(json.dumps({"database": str(Path(args.db)), "status": "initialized"}))
        return 0

    if args.command == "ui":
        from .api.ui import serve_ui

        serve_ui(root=args.root, host=args.host, port=args.port)
        return 0

    config = load_config(args.config) if getattr(args, "config", None) else load_config()
    if args.command == "collect":
        adapter_type = ADAPTERS[args.source]
        adapter = adapter_type(config=config.sources.get(args.source, {}))
        records = adapter.search(
            SearchRequest(
                query=args.query,
                per_page=args.per_page,
                cursor=args.cursor,
                from_date=args.from_date,
                to_date=args.to_date,
            )
        )
        with LibraryStore(args.db) as store:
            imported = store.upsert_many(iter(records))
            total = store.count()
        print(json.dumps({"source": args.source, "imported": imported, "total_records": total}))
        return 0

    if args.command == "import-snapshot":
        records = iter_openalex_snapshot(args.path) if args.source == "openalex" else iter_normalized_jsonl(args.path)
        if args.limit is not None:
            if args.limit < 0:
                raise ValueError("--limit must be non-negative")
            records = (record for index, record in enumerate(records) if index < args.limit)
        with LibraryStore(args.db) as store:
            imported = store.upsert_many(records)
            total = store.count()
        print(json.dumps({"source": args.source, "imported": imported, "total_records": total}))
        return 0

    if args.command == "select":
        with LibraryStore(args.db) as store:
            result = select_publications(list(store.iter_publications()), config, max_items=args.max_items)
        written = write_manifest(args.output, result)
        print(
            json.dumps(
                {
                    "manifest": str(Path(args.output)),
                    "selected": written,
                    "rejected": len(result.rejected),
                    "usage_bytes": result.usage_bytes,
                },
                sort_keys=True,
            )
        )
        return 0

    raise AssertionError(f"Unhandled command: {args.command}")
