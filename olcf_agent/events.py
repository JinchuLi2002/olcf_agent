"""Append-only event logging."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from olcf_agent.files import append_jsonl
from olcf_agent.files import read_jsonl
from olcf_agent.ids import new_id
from olcf_agent.ids import now_s


class EventLog:
    """Write runtime events to events.jsonl."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.path = run_dir / "events.jsonl"

    def emit(self, event: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        record = {
            "event_id": new_id("evt"),
            "timestamp": now_s(),
            "event": event,
            "run_id": self.run_dir.name,
            "payload": payload or {},
        }
        append_jsonl(self.path, record)
        return record

    def read(self) -> list[dict[str, Any]]:
        return read_jsonl(self.path)
