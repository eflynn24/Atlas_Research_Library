# Atlas Research Library

Atlas is a local, metadata-first digital library. It provides the discovery and navigation experience of a large textbook and research collection without storing the books or papers themselves. The first populated pilot is built from real OpenAlex, Open Textbook Library and Open Library metadata snapshots. No PDF, EPUB or other full-text document is downloaded.

## Quick start with Docker

Install Docker Desktop (or Docker Engine with the Compose v2 plugin), clone this repository, and run:

```bash
./start.sh
```

The launcher builds and starts the app, waits for the backend health check, and opens your browser. You can also [open the Textbook Library UI](http://127.0.0.1:8765) after startup. To stop it, run `docker compose down` from the repository folder. Docker keeps your catalog and selection files in the local `data/` folder.

A clean checkout starts with the five verified pilot textbooks and 20 additional programming-book metadata records. If a prepared catalog already exists in `data/`, the launcher uses it as-is. If the complete source snapshots are present but the catalog has not been built yet, the container prepares the full catalog on first launch. The seed collection contains metadata and remote cover URLs only; it does not contain book files or downloaded cover images.

## Start locally

The repository contains the application and configuration. Runtime source snapshots, generated manifests, query indexes, and selection checkpoints live under `data/` and are intentionally excluded from version control; provide or collect those metadata inputs before preparing a populated catalog.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .
libgen prepare-library
libgen ui
```

Open <http://127.0.0.1:8765>. `prepare-library` expects the source metadata snapshots described in `data/` and normalizes them into selected JSON/JSONL manifests and the canonical metadata catalog. The interface uses server-side filtering and pagination; it does not load the catalog into the browser. A fresh checkout without local metadata inputs must populate those inputs before launching the catalog UI.

On Windows, run the same commands from WSL. The UI binds to localhost by default.

## Current populated pilot

- 1,080 selected, deduplicated textbook works across the configured subject areas.
- 10,000 selected OpenAlex works in the research pilot. The exact resource-type counts are shown in the dashboard; not every OpenAlex work is classified as a journal article.
- Open Textbook Library records include source-provided ISBN, license, format/location, description and review metadata where present. Open Library is used for work/edition and cover enrichment; it is not treated as textbook evidence unless the returned source subject explicitly identifies textbooks.
- The displayed book-size and research-document-size figures are planning estimates, not measured files. Actual acquired document bytes remain zero.
- Open Textbook Library review institutions are shown only as review provenance, not as proof of university adoption.

## Library interface

The UI includes Dashboard, Textbooks, Reading List, Research Articles, Technical Documentation, Subject Collections, Publication Discovery, Final Selection, Acquisition Manager, Metadata Sources, Storage Management, and AI Research Assistant pages. Navigation follows discipline → topic → resource type → education level. The textbook shelf uses large cover-forward cards, subject and audience filters, and edition/publisher/availability controls; missing source covers remain labeled placeholders. Audience levels are derived only from source metadata text. Saved books and records persist in `data/checkpoints/reading_list.json`; this stores only catalog identifiers and timestamps.

The bookshelf includes an editable learning-path builder seeded with the requested machine-learning progression. Each stage retrieves matching selected textbooks from the live catalog, displays their recorded audience labels, and can be reordered or extended with configured/custom topic phrases. The sequence is a user-editable guide, not an automatically inferred prerequisite graph.

Final Selection provides server-paginated review of the complete catalog with filters for discipline, decision state, resource type, publication type, citations, and acquisition state. It shows live counts and estimated storage by discipline, and supports per-record or bulk decisions (`selected`, `shortlisted`, `discovered`, `needs_review`, `excluded`, `unavailable`), priority edits, category and subtopic reassignment, and multiple sort orders. Checkboxes queue rows for bulk actions; they do not change acquisition status. Decisions are durably appended to `data/checkpoints/selection_decisions.jsonl` and reflected immediately in the catalog view. A stale-manifest banner appears after edits; use **Regenerate manifests** to export the updated selected set. This workflow changes metadata decisions only—no documents are downloaded. The AI Research Assistant currently performs traceable catalog search only; a local LLM is not connected yet. The acquisition manager reports authorized source locations and status but does not download documents.

## Generated catalog files

The selected catalog is under `data/manifests/final_v1/`:

- `master_catalog.jsonl` and `master_catalog.json`
- `textbooks.jsonl` and `textbooks.json`
- `research_articles.jsonl` and `research_articles.json`
- `technical_documentation.jsonl` and `technical_documentation.json`
- `reference_books.json`, `priority_textbooks.json`, and `textbook_editions.json`
- `selection_summary.json`, `storage_estimates.json`, `coverage_report.json`, and `quality_report.json`
- `categories/<category>/manifest.json` and `manifest.jsonl` for each discipline

`data/catalog/catalog.jsonl` is the canonical, portable catalog of identified records; selection edits remain in a small append-only JSONL decision log so manual choices survive catalog rebuilds. The optional `data/catalog/library.duckdb` file is a compact, rebuildable server-side query projection and contains offsets back into the canonical JSONL rather than a second copy of every full publication record. It is regenerated automatically if missing or stale and can be deleted without losing catalog data. The UI does not require Parquet or a large persistent database. Raw metadata and resumable source checkpoints are kept under `data/raw_metadata/` and `data/checkpoints/`.

## Configuration and credentials

The resolved taxonomy and per-category progressive targets are in `config/taxonomy.json`. Source-subject mappings for textbook discovery are recorded in `config/textbook_taxonomy.json`; these are curated discovery scopes using verified source IDs, not claims that two taxonomies are formally equivalent. Ranking weights, quotas and source settings remain editable in `config/`. API credentials belong in environment variables listed in `.env.example`; do not put credentials in configuration files or manifests.

## Docker details

`start.sh` wraps these Docker Compose commands and opens the UI once its health endpoint responds:

```bash
docker compose up --build
```

The container starts the UI at [http://127.0.0.1:8765](http://127.0.0.1:8765). Data and configuration are mounted as persistent volumes; no document acquisition is started. The launcher requires `docker`, Docker Compose v2, and `curl`.

## Pipeline commands

```bash
libgen process-textbooks   # normalize and rank persisted textbook metadata
python -m scripts.process_openalex_pilot  # rank the persisted OpenAlex pilot snapshot
libgen build-manifests     # export selected JSON and JSONL manifests
libgen build-catalog       # rebuild canonical JSONL and optional DuckDB query projection
libgen prepare-library     # run the textbook → manifest → catalog stages
```

Source adapters under `src/sources/` support metadata collection independently. API credentials and rate limits are configured per source. Full-text acquisition remains a separate future phase and is not called by any command above.
