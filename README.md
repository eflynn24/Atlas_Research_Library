# Atlas Research Library

Atlas is a local, metadata-first digital library. It provides the discovery and navigation experience of a large textbook and research collection without storing the books or papers themselves. The first populated pilot is built from real OpenAlex, Open Textbook Library and Open Library metadata snapshots. No PDF, EPUB or other full-text document is downloaded.

[Atlas_Research_Library](http://127.0.0.1:8766)

## Quick start with Docker

Install Docker Desktop (or Docker Engine with the Compose v2 plugin), clone this repository, and run:

```bash
./start.sh
```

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

## Configuration and credentials

`start.sh` wraps these Docker Compose commands and opens the UI once its health endpoint responds:

```bash
docker compose up --build
```

The container starts the UI at [http://127.0.0.1:8765](http://127.0.0.1:8766). Data and configuration are mounted as persistent volumes; no document acquisition is started. The launcher requires `docker`, Docker Compose v2, and `curl`.

## Pipeline commands

```bash
libgen process-textbooks   # normalize and rank persisted textbook metadata
python -m scripts.process_openalex_pilot  # rank the persisted OpenAlex pilot snapshot
libgen build-manifests     # export selected JSON and JSONL manifests
libgen build-catalog       # rebuild canonical JSONL and optional DuckDB query projection
libgen prepare-library     # run the textbook → manifest → catalog stages
```
