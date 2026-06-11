"""Durable job table and job-monitor logic."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any, Protocol

from olcf_agent.events import EventLog
from olcf_agent.files import read_json
from olcf_agent.files import write_json_atomic
from olcf_agent.ids import now_s
from olcf_agent.wake import Inbox
from olcf_agent.wake import build_wake_message

TERMINAL_STATUSES = {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "NODE_FAIL"}


@dataclasses.dataclass
class JobRecord:
    job_id: str
    scheduler: str
    status: str
    submitted_at: float
    last_checked_at: float
    submit_script: str
    stdout: str
    stderr: str
    wake_on: list[str]
    metadata: dict[str, Any] = dataclasses.field(default_factory=dict)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "JobRecord":
        return cls(
            job_id=str(value["job_id"]),
            scheduler=str(value.get("scheduler", "unknown")),
            status=str(value.get("status", "UNKNOWN")),
            submitted_at=float(value.get("submitted_at", now_s())),
            last_checked_at=float(value.get("last_checked_at", 0.0)),
            submit_script=str(value.get("submit_script", "")),
            stdout=str(value.get("stdout", "")),
            stderr=str(value.get("stderr", "")),
            wake_on=list(value.get("wake_on") or ["COMPLETED", "FAILED", "TIMEOUT"]),
            metadata=dict(value.get("metadata") or {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @property
    def is_terminal(self) -> bool:
        return self.status.upper() in TERMINAL_STATUSES


class JobStore:
    def __init__(self, run_dir: Path) -> None:
        self.path = run_dir / "jobs.json"

    def load(self) -> list[JobRecord]:
        value = read_json(self.path, [])
        if not isinstance(value, list):
            return []
        records = []
        for item in value:
            if isinstance(item, dict) and "job_id" in item:
                records.append(JobRecord.from_dict(item))
        return records

    def save(self, jobs: list[JobRecord]) -> None:
        write_json_atomic(self.path, [job.to_dict() for job in jobs])

    def get(self, job_id: str) -> JobRecord | None:
        return next((job for job in self.load() if job.job_id == job_id), None)

    def upsert(self, record: JobRecord) -> None:
        jobs = self.load()
        for index, job in enumerate(jobs):
            if job.job_id == record.job_id:
                jobs[index] = record
                break
        else:
            jobs.append(record)
        self.save(jobs)

    def active(self) -> list[JobRecord]:
        return [job for job in self.load() if not job.is_terminal]


class Scheduler(Protocol):
    name: str

    def submit(
        self,
        *,
        script: str,
        job_name: str,
        work_dir: Path,
        wake_on: list[str] | None = None,
    ) -> JobRecord:
        ...

    def check(self, job: JobRecord) -> JobRecord:
        ...

    def cancel(self, job: JobRecord) -> JobRecord:
        ...


class JobMonitor:
    """Poll scheduler state and append wake messages for meaningful changes."""

    def __init__(
        self,
        *,
        run_dir: Path,
        scheduler: Scheduler,
        job_store: JobStore,
        inbox: Inbox,
        event_log: EventLog,
    ) -> None:
        self.run_dir = run_dir
        self.scheduler = scheduler
        self.job_store = job_store
        self.inbox = inbox
        self.event_log = event_log

    def poll_once(self) -> list[JobRecord]:
        changed: list[JobRecord] = []
        for job in self.job_store.active():
            previous = job.status
            updated = self.scheduler.check(job)
            updated.last_checked_at = now_s()
            self.job_store.upsert(updated)
            if updated.status != previous:
                changed.append(updated)
                self.event_log.emit(
                    "job_status_changed",
                    {
                        "job_id": updated.job_id,
                        "previous_status": previous,
                        "status": updated.status,
                    },
                )
                if updated.status.upper() in {status.upper() for status in updated.wake_on}:
                    self.inbox.append(
                        build_wake_message(
                            sender="job-monitor",
                            content=f"Job {updated.job_id} changed to {updated.status}.",
                            refs={
                                "job_id": updated.job_id,
                                "stdout": updated.stdout,
                                "stderr": updated.stderr,
                            },
                        ),
                    )
        return changed
