"""Append-only JSONL persistence for manual selection decisions."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable


def iter_decision_events(path: Path) -> Iterable[dict[str, Any]]:
    if not path.is_file():
        return
    with path.open("rb") as handle:
        line_number = 0
        while True:
            line = handle.readline()
            if not line:
                break
            line_number += 1
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as error:
                # An interrupted append can only damage its last, unterminated row.
                if not line.endswith(b"\n"):
                    break
                raise ValueError(f"Invalid selection decision at {path}:{line_number}") from error
            if isinstance(value, dict) and value.get("publication_id"):
                yield value


def load_selection_overrides(data_root: Path) -> tuple[dict[str, dict[str, Any]], str | None]:
    """Load the latest decision per publication; retain legacy JSON compatibility."""
    overrides: dict[str, dict[str, Any]] = {}
    updated_at: str | None = None
    legacy_path = data_root / "checkpoints" / "selection_overrides.json"
    try:
        legacy = json.loads(legacy_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        legacy = {}
    if isinstance(legacy, dict):
        records = legacy.get("records", {})
        if isinstance(records, dict):
            overrides.update({str(key): dict(value) for key, value in records.items() if isinstance(value, dict)})
        updated_at = str(legacy.get("updated_at")) if legacy.get("updated_at") else None

    log_path = data_root / "checkpoints" / "selection_decisions.jsonl"
    for event in iter_decision_events(log_path):
        publication_id = str(event["publication_id"])
        overrides[publication_id] = {**overrides.get(publication_id, {}), **event}
        event_time = str(event.get("updated_at") or "")
        if event_time and (updated_at is None or event_time > updated_at):
            updated_at = event_time
    return overrides, updated_at


def append_selection_decisions(path: Path, events: list[dict[str, Any]]) -> None:
    if not events:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = b"".join(
        json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        for event in events
    )
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0, os.SEEK_END)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            try:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
