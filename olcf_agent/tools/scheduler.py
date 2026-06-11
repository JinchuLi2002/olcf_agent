"""Scheduler adapters."""

from __future__ import annotations

import itertools
import subprocess
from pathlib import Path

from olcf_agent.ids import now_s
from olcf_agent.jobs import JobRecord


class SlurmScheduler:
    """Thin Slurm adapter for real systems."""

    name = "slurm"

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir

    def submit(
        self,
        *,
        script: str,
        job_name: str,
        work_dir: Path,
        wake_on: list[str] | None = None,
    ) -> JobRecord:
        job_dir = work_dir / "artifacts" / "jobs" / job_name
        job_dir.mkdir(parents=True, exist_ok=True)
        submit_script = job_dir / "submit_script.sh"
        stdout = job_dir / "stdout.txt"
        stderr = job_dir / "stderr.txt"
        submit_script.write_text(script, encoding="utf-8")
        result = subprocess.run(
            ["sbatch", "--parsable", str(submit_script)],
            check=True,
            text=True,
            capture_output=True,
        )
        job_id = result.stdout.strip().split(";", 1)[0]
        final_dir = work_dir / "artifacts" / "jobs" / job_id
        if final_dir != job_dir:
            final_dir.mkdir(parents=True, exist_ok=True)
            final_script = final_dir / "submit_script.sh"
            final_script.write_text(script, encoding="utf-8")
            submit_script = final_script
            stdout = final_dir / "stdout.txt"
            stderr = final_dir / "stderr.txt"
        now = now_s()
        return JobRecord(
            job_id=job_id,
            scheduler=self.name,
            status="SUBMITTED",
            submitted_at=now,
            last_checked_at=now,
            submit_script=str(submit_script),
            stdout=str(stdout),
            stderr=str(stderr),
            wake_on=wake_on or ["COMPLETED", "FAILED", "TIMEOUT"],
            metadata={"job_name": job_name},
        )

    def check(self, job: JobRecord) -> JobRecord:
        active = subprocess.run(
            ["squeue", "-h", "-j", job.job_id, "-o", "%T"],
            text=True,
            capture_output=True,
        )
        status = active.stdout.strip().splitlines()
        if status:
            job.status = status[0].strip().upper()
            return job
        history = subprocess.run(
            ["sacct", "-j", job.job_id, "--format=State", "--noheader", "--parsable2"],
            text=True,
            capture_output=True,
        )
        states = [
            line.split("|", 1)[0].strip().upper()
            for line in history.stdout.splitlines()
            if line.strip()
        ]
        job.status = next(itertools.chain(states, ["UNKNOWN"]))
        return job

    def cancel(self, job: JobRecord) -> JobRecord:
        subprocess.run(["scancel", job.job_id], check=False)
        job.status = "CANCELLED"
        return job


def scheduler_from_name(name: str, run_dir: Path):
    value = name.lower()
    if value in {"slurm", "frontier", "olcf-frontier"}:
        return SlurmScheduler(run_dir)
    raise ValueError(f"unknown scheduler: {name}")
