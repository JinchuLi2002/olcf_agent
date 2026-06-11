from __future__ import annotations

from pathlib import Path

from olcf_agent.files import read_json
from olcf_agent.files import read_jsonl
from olcf_agent.ids import now_s
from olcf_agent.jobs import JobRecord
from olcf_agent.jobs import JobStore
from olcf_agent.langgraph_turn import TurnLimits
from olcf_agent.langgraph_turn import TurnResult
from olcf_agent.runtime import LoginAgentRuntime
from olcf_agent.runtime import RuntimeConfig
from olcf_agent.tools.runtime_tools import RuntimeTools
from olcf_agent.wake import WakeMessage


class FakeScheduler:
    name = "fake-slurm"

    def __init__(self) -> None:
        self.counter = 0
        self.checks: dict[str, int] = {}

    def submit(
        self,
        *,
        script: str,
        job_name: str,
        work_dir: Path,
        wake_on: list[str] | None = None,
    ) -> JobRecord:
        self.counter += 1
        job_id = f"job-{self.counter}"
        job_dir = work_dir / "artifacts" / "jobs" / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        submit_script = job_dir / "submit_script.sh"
        stdout = job_dir / "stdout.txt"
        stderr = job_dir / "stderr.txt"
        submit_script.write_text(script, encoding="utf-8")
        stdout.write_text("fake scheduler output\n", encoding="utf-8")
        stderr.write_text("", encoding="utf-8")
        self.checks[job_id] = 0
        timestamp = now_s()
        return JobRecord(
            job_id=job_id,
            scheduler=self.name,
            status="QUEUED",
            submitted_at=timestamp,
            last_checked_at=timestamp,
            submit_script=str(submit_script),
            stdout=str(stdout),
            stderr=str(stderr),
            wake_on=wake_on or ["COMPLETED", "FAILED", "TIMEOUT"],
        )

    def check(self, job: JobRecord) -> JobRecord:
        self.checks[job.job_id] = self.checks.get(job.job_id, 0) + 1
        job.status = "RUNNING" if self.checks[job.job_id] == 1 else "COMPLETED"
        return job

    def cancel(self, job: JobRecord) -> JobRecord:
        job.status = "CANCELLED"
        return job


class ScriptedTurnRunner:
    def run_turn(
        self,
        *,
        wake: WakeMessage,
        state_packet: dict,
        tools: RuntimeTools,
        limits: TurnLimits,
    ) -> TurnResult:
        if wake.sender == "job-monitor":
            job_id = str(wake.refs["job_id"])
            tools.read_job_output(job_id=job_id)
            tools.update_memory(
                updates={
                    "completed_work": [
                        {"job_id": job_id, "summary": "processed returned job"},
                    ],
                },
            )
            tools.end_turn(reason="processed job wake")
            return TurnResult(
                status="ended",
                summary="processed job wake",
                tool_calls=tools.state.tool_calls,
                ended=tools.state.ended,
            )
        tools.submit_job(
            script="#!/bin/bash\necho fake\n",
            job_name="test-analysis",
        )
        tools.update_memory(
            updates={"campaign_summary": f"Received user request: {wake.content}"},
        )
        tools.end_turn(reason="submitted job")
        return TurnResult(
            status="ended",
            summary="submitted job",
            tool_calls=tools.state.tool_calls,
            ended=tools.state.ended,
        )


def runtime_for(run_dir: Path, *, max_cycles: int) -> LoginAgentRuntime:
    return LoginAgentRuntime(
        RuntimeConfig(
            run_dir=run_dir,
            run_id="test-run",
            scheduler="frontier",
            max_cycles=max_cycles,
            poll_interval_s=0,
        ),
        scheduler=FakeScheduler(),
        turn_runner=ScriptedTurnRunner(),
    )


def test_runtime_processes_initial_query_and_records_job(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    runtime = runtime_for(run_dir, max_cycles=1)

    assert runtime.run(query="analyze dataset x") == 0

    jobs = JobStore(run_dir).load()
    events = read_jsonl(run_dir / "events.jsonl")
    memory = read_json(run_dir / "memory.json", {})

    assert len(jobs) == 1
    assert jobs[0].status == "QUEUED"
    assert any(event["event"] == "wake_finished" for event in events)
    assert "analyze dataset x" in memory["campaign_summary"]


def test_runtime_polls_job_and_self_wakes_on_completion(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    scheduler = FakeScheduler()
    LoginAgentRuntime(
        RuntimeConfig(
            run_dir=run_dir,
            run_id="test-run",
            scheduler="frontier",
            max_cycles=1,
            poll_interval_s=0,
        ),
        scheduler=scheduler,
        turn_runner=ScriptedTurnRunner(),
    ).run(query="analyze dataset x")

    LoginAgentRuntime(
        RuntimeConfig(
            run_dir=run_dir,
            run_id="test-run",
            scheduler="frontier",
            max_cycles=3,
            poll_interval_s=0,
        ),
        scheduler=scheduler,
        turn_runner=ScriptedTurnRunner(),
    ).run()

    jobs = JobStore(run_dir).load()
    inbox = read_jsonl(run_dir / "inbox.jsonl")
    processed = read_json(run_dir / "processed_messages.json", [])
    memory = read_json(run_dir / "memory.json", {})

    assert jobs[0].status == "COMPLETED"
    assert any(message["sender"] == "job-monitor" for message in inbox)
    assert len(processed) >= 2
    assert memory["completed_work"]


def test_runtime_status_is_restartable(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    runtime_for(run_dir, max_cycles=1).run(query="start")
    runtime_for(run_dir, max_cycles=1).run()

    status = read_json(run_dir / "status.json", {})

    assert status["run_id"] == "test-run"
    assert status["status"] == "stopped"
