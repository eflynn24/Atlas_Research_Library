#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR"

APP_URL=${LIBGEN_APP_URL:-http://127.0.0.1:8765}

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker was not found. Install Docker Desktop or Docker Engine with Compose, then run ./start.sh again." >&2
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "Docker Compose v2 is required. Update Docker Desktop or install the Compose plugin." >&2
  exit 1
fi
if ! command -v curl >/dev/null 2>&1; then
  echo "curl is required so start.sh can wait until the catalog UI is ready." >&2
  exit 1
fi

echo "Starting the textbook library with Docker Compose..."
docker compose up -d --build

printf "Waiting for the catalog UI"
ready=0
attempt=1
while [ "$attempt" -le 60 ]; do
  if curl --silent --show-error --fail "$APP_URL/api/health" >/dev/null 2>&1; then
    ready=1
    break
  fi
  printf "."
  sleep 2
  attempt=$((attempt + 1))
done
printf "\n"

if [ "$ready" -ne 1 ]; then
  echo "The UI did not become ready. Recent container logs:"
  docker compose logs --tail=80 research-library
  exit 1
fi

echo "Textbook Library is ready: $APP_URL"
if command -v xdg-open >/dev/null 2>&1; then
  xdg-open "$APP_URL" >/dev/null 2>&1 || true
elif command -v open >/dev/null 2>&1; then
  open "$APP_URL" >/dev/null 2>&1 || true
elif command -v powershell.exe >/dev/null 2>&1; then
  powershell.exe -NoProfile -Command "Start-Process '$APP_URL'" >/dev/null 2>&1 || true
else
  echo "Open this link in your browser: $APP_URL"
fi
