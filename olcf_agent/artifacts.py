"""Artifact registry for job outputs and analysis products."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from olcf_agent.files import read_json
from olcf_agent.files import write_json_atomic
from olcf_agent.ids import new_id
from olcf_agent.ids import now_s


class ArtifactStore:
    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.path = run_dir / "artifacts.json"

    def load(self) -> list[dict[str, Any]]:
        value = read_json(self.path, [])
        return value if isinstance(value, list) else []

    def save(self, artifacts: list[dict[str, Any]]) -> None:
        write_json_atomic(self.path, artifacts)

    def register(
        self,
        *,
        path: str | Path,
        kind: str,
        label: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        record = {
            "artifact_id": new_id("artifact"),
            "timestamp": now_s(),
            "path": str(path),
            "kind": kind,
            "label": label,
            "metadata": metadata or {},
        }
        artifacts = self.load()
        artifacts.append(record)
        self.save(artifacts)
        return record
