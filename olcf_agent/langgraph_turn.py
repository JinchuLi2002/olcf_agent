"""Bounded per-wake turn runners."""

from __future__ import annotations

import dataclasses
import json
from typing import Any, Protocol

from olcf_agent.jobs import JobRecord
from olcf_agent.tools.runtime_tools import RuntimeTools
from olcf_agent.wake import WakeMessage


@dataclasses.dataclass(frozen=True)
class TurnLimits:
    max_tool_calls_per_wake: int = 8
    max_wall_time_per_wake_s: float = 300.0
    max_recent_messages: int = 8
    max_recent_tool_results: int = 8


@dataclasses.dataclass
class TurnResult:
    status: str
    summary: str
    tool_calls: int
    ended: bool
    memory_updates: dict[str, Any] = dataclasses.field(default_factory=dict)


class TurnRunner(Protocol):
    def run_turn(
        self,
        *,
        wake: WakeMessage,
        state_packet: dict[str, Any],
        tools: RuntimeTools,
        limits: TurnLimits,
    ) -> TurnResult:
        ...


class LangGraphTurnRunner:
    """LangGraph-backed turn runner.

    This class is isolated behind the TurnRunner protocol so the persistent
    runtime can be tested without replacing the production LangGraph path.
    """

    def __init__(self, *, model: Any, system_prompt: str = "") -> None:
        self.model = model
        self.system_prompt = system_prompt

    def run_turn(
        self,
        *,
        wake: WakeMessage,
        state_packet: dict[str, Any],
        tools: RuntimeTools,
        limits: TurnLimits,
    ) -> TurnResult:
        try:
            from langchain_core.tools import tool
            from langgraph.prebuilt import create_react_agent
        except Exception as exc:  # pragma: no cover - optional dependency path
            raise RuntimeError(
                "LangGraph runner requires optional dependencies: "
                "pip install 'olcf-agent[langgraph]'"
            ) from exc

        tool_state = tools.state

        @tool
        def submit_job(script: str, job_name: str = "olcf-agent-job") -> str:
            """Submit a scheduler job and return its job record."""
            return json.dumps(tools.submit_job(script=script, job_name=job_name)["result"])

        @tool
        def check_job_status(job_id: str) -> str:
            """Check scheduler status for a job id."""
            return json.dumps(tools.check_job_status(job_id=job_id)["result"])

        @tool
        def read_job_output(job_id: str) -> str:
            """Read stdout/stderr for a known job id."""
            return json.dumps(tools.read_job_output(job_id=job_id)["result"])

        @tool
        def update_memory(updates: dict[str, Any]) -> str:
            """Merge compact summary-memory updates into memory.json."""
            return json.dumps(tools.update_memory(updates=updates)["result"])

        @tool
        def end_turn(reason: str = "") -> str:
            """End the current wake turn and return control to the runtime."""
            return json.dumps(tools.end_turn(reason=reason)["result"])

        app = create_react_agent(
            self.model,
            [submit_job, check_job_status, read_job_output, update_memory, end_turn],
        )
        prompt = {
            "wake_message": wake.to_dict(),
            "runtime_state": state_packet,
            "required_protocol": (
                "Call end_turn when this wake is complete. "
                f"Do not exceed {limits.max_tool_calls_per_wake} tool calls."
            ),
        }
        result = app.invoke(
            {
                "messages": [
                    ("system", self.system_prompt),
                    ("user", json.dumps(prompt, indent=2, sort_keys=True)),
                ],
            },
        )
        if tool_state.tool_calls > limits.max_tool_calls_per_wake:
            return TurnResult(
                status="cutoff",
                summary="Tool-call limit exceeded.",
                tool_calls=tool_state.tool_calls,
                ended=tool_state.ended,
            )
        return TurnResult(
            status="ended" if tool_state.ended else "waiting",
            summary=str(result)[-1000:],
            tool_calls=tool_state.tool_calls,
            ended=tool_state.ended,
        )


def active_jobs_payload(jobs: list[JobRecord]) -> list[dict[str, Any]]:
    return [
        {
            "job_id": job.job_id,
            "status": job.status,
            "scheduler": job.scheduler,
            "stdout": job.stdout,
            "stderr": job.stderr,
        }
        for job in jobs
    ]
