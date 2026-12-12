#!/bin/sh
set -eu

DATA_ROOT=${LIBGEN_DATA_ROOT:-/app/data}
CATALOG="$DATA_ROOT/catalog/catalog.jsonl"
TEXTBOOK_EXPORT="$DATA_ROOT/manifests/final_v1/textbooks.json"

if [ ! -s "$CATALOG" ]; then
  if [ -s "$DATA_ROOT/manifests/pilot_v1/summary.json" ] && [ -s "$DATA_ROOT/manifests/textbooks_v1/textbooks.jsonl" ]; then
    echo "Preparing the supplied full metadata snapshots..."
    libgen prepare-library
  else
    echo "No prepared catalog found; building the included textbook metadata pilot..."
    python -m scripts.build_catalog
    python -m scripts.build_final_manifests
  fi
elif [ ! -s "$TEXTBOOK_EXPORT" ]; then
  echo "Generating selected JSON and JSONL manifests from the existing catalog seed..."
  python -m scripts.build_final_manifests
fi

exec libgen ui --host 0.0.0.0 --port 8765 --root "$DATA_ROOT"
