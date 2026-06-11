"""Tools exposed to a per-wake reasoning loop."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from olcf_agent.artifacts import ArtifactStore
from olcf_agent.events import EventLog
from olcf_agent.jobs import JobStore
from olcf_agent.jobs import Scheduler
from olcf_agent.memory import MemoryStore


@dataclasses.dataclass
class ToolExecutionState:
    tool_calls: int = 0
    ended: bool = False
    end_reason: str = ""


class RuntimeTools:
    """Concrete local tools that mutate durable runtime state."""

    def __init__(
        self,
        *,
        run_dir: Path,
        scheduler: Scheduler,
        job_store: JobStore,
        memory_store: MemoryStore,
        artifact_store: ArtifactStore,
        event_log: EventLog,
        state: ToolExecutionState | None = None,
    ) -> None:
        self.run_dir = run_dir
        self.scheduler = scheduler
        self.job_store = job_store
        self.memory_store = memory_store
        self.artifact_store = artifact_store
        self.event_log = event_log
        self.state = state or ToolExecutionState()

    def _record_call(self, name: str, arguments: dict[str, Any], result: Any) -> dict[str, Any]:
        self.state.tool_calls += 1
        payload = {
            "tool_name": name,
            "arguments": arguments,
            "result": result,
            "tool_call_index": self.state.tool_calls,
        }
        self.event_log.emit("tool_call_finished", payload)
        return payload

    def submit_job(
        self,
        *,
        script: str,
        job_name: str = "olcf-agent-job",
        wake_on: list[str] | None = None,
    ) -> dict[str, Any]:
        record = self.scheduler.submit(
            script=script,
            job_name=job_name,
            work_dir=self.run_dir,
            wake_on=wake_on,
        )
        self.job_store.upsert(record)
        self.artifact_store.register(
            path=record.submit_script,
            kind="submit_script",
            label=f"Submit script for {record.job_id}",
            metadata={"job_id": record.job_id},
        )
        result = record.to_dict()
        return self._record_call(
            "submit_job",
            {"job_name": job_name, "wake_on": wake_on or record.wake_on},
            result,
        )

    def check_job_status(self, *, job_id: str) -> dict[str, Any]:
        record = self.job_store.get(job_id)
        if record is None:
            result = {"error": f"unknown job id: {job_id}"}
            return self._record_call("check_job_status", {"job_id": job_id}, result)
        updated = self.scheduler.check(record)
        self.job_store.upsert(updated)
        return self._record_call(
            "check_job_status",
            {"job_id": job_id},
            updated.to_dict(),
        )

    def cancel_job(self, *, job_id: str) -> dict[str, Any]:
        record = self.job_store.get(job_id)
        if record is None:
            result = {"error": f"unknown job id: {job_id}"}
            return self._record_call("cancel_job", {"job_id": job_id}, result)
        updated = self.scheduler.cancel(record)
        self.job_store.upsert(updated)
        return self._record_call("cancel_job", {"job_id": job_id}, updated.to_dict())

    def read_job_output(self, *, job_id: str, max_chars: int = 4000) -> dict[str, Any]:
        record = self.job_store.get(job_id)
        if record is None:
            result = {"error": f"unknown job id: {job_id}"}
            return self._record_call("read_job_output", {"job_id": job_id}, result)
        stdout = Path(record.stdout)
        stderr = Path(record.stderr)
        result = {
            "job_id": job_id,
            "stdout": stdout.read_text(errors="replace")[:max_chars] if stdout.exists() else "",
            "stderr": stderr.read_text(errors="replace")[:max_chars] if stderr.exists() else "",
            "stdout_path": record.stdout,
            "stderr_path": record.stderr,
        }
        self.artifact_store.register(
            path=record.stdout,
            kind="job_stdout",
            label=f"Stdout for {job_id}",
            metadata={"job_id": job_id},
        )
        return self._record_call("read_job_output", {"job_id": job_id}, result)

    def update_memory(self, *, updates: dict[str, Any]) -> dict[str, Any]:
        memory = self.memory_store.merge(updates)
        return self._record_call("update_memory", {"updates": updates}, memory)

    def end_turn(self, *, reason: str = "") -> dict[str, Any]:
        self.state.ended = True
        self.state.end_reason = reason
        return self._record_call("end_turn", {"reason": reason}, {"ended": True})
