"""Durable summary memory for bounded wake prompts."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from olcf_agent.files import read_json
from olcf_agent.files import write_json_atomic


DEFAULT_MEMORY: dict[str, Any] = {
    "campaign_summary": "",
    "completed_work": [],
    "failed_attempts": [],
    "active_hypotheses": [],
    "known_artifacts": [],
    "open_questions": [],
    "next_actions": [],
}


class MemoryStore:
    def __init__(self, run_dir: Path) -> None:
        self.path = run_dir / "memory.json"

    def load(self) -> dict[str, Any]:
        value = read_json(self.path, DEFAULT_MEMORY)
        if not isinstance(value, dict):
            value = {}
        merged = dict(DEFAULT_MEMORY)
        merged.update(value)
        return merged

    def save(self, value: dict[str, Any]) -> None:
        merged = dict(DEFAULT_MEMORY)
        merged.update(value)
        write_json_atomic(self.path, merged)

    def merge(self, updates: dict[str, Any]) -> dict[str, Any]:
        memory = self.load()
        for key, value in updates.items():
            if key not in memory:
                memory[key] = value
                continue
            current = memory[key]
            if isinstance(current, list):
                if isinstance(value, list):
                    current.extend(value)
                else:
                    current.append(value)
            elif isinstance(current, str) and isinstance(value, str):
                memory[key] = value
            else:
                memory[key] = value
        self.save(memory)
        return memory
