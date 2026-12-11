# Catalog pipeline scripts

Run commands from the repository root with the project environment activated.

```bash
python -m scripts.process_openalex_pilot
python scripts/process_textbooks.py
python -m scripts.build_final_manifests
python -m scripts.build_catalog
```

`process_openalex_pilot` reads persisted OpenAlex work JSONL pages, ranks by observed topic relevance, citation percentile and recency, and writes the 10,000-record selected pilot plus its discovered candidates. `process_textbooks.py` combines persisted Open Textbook Library and Open Library records, groups editions under source work IDs, and emits textbook selections and review candidates. `build_final_manifests` applies the append-only manual decision log, writes the selected type/category manifests and quality/storage reports, and `build_catalog` streams normalized publication records into the canonical `data/catalog/catalog.jsonl` file. It builds an optional compact DuckDB projection containing searchable metadata and byte offsets into JSONL; it does not create a second full-record store or require Parquet.

`data/checkpoints/` contains page cursors, source snapshots and selection overrides. Re-running a processor is idempotent against its persisted inputs. The scripts never download publication full text.
