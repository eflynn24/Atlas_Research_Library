# Research Library Roadmap

## Current pilot: Phases 1–3

- Resolve source-owned OpenAlex topics, fields, and subfields and official arXiv subject codes into `config/taxonomy.json`.
- Collect up to 1,000 eligible records per configured category for the 10,000-record pilot.
- Persist source pages and cursors so a run can resume; never download full text.
- Normalize, deduplicate, classify, rank, validate, and export category JSON/JSONL plus the master JSONL.
- Record estimated storage, subject coverage, and metadata quality in each pilot report.

## Progressive targets

| Batch | Total target |
| --- | ---: |
| Pilot | 10,000 |
| Initial collection | 100,000 |
| Large-scale validation | 500,000 |
| Expanded collection | 1,000,000 |
| Final target | 2,179,163 |

The target counts use the configured category quotas and a 3 MB average article estimate; technical books use 20 MB each. At 5 MB/article, the supplied target counts exceed the 7.5 TB allocation and must be reduced by the storage planner.

## Later phases

- Phase 4 acquisition remains disabled until the dedicated storage drive is available and then must only retrieve authorized copies.
- Phase 5 document processing, hybrid retrieval, local LLM integration, and MCP remain planned.
