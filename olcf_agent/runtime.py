"""Persistent single-agent runtime."""

from __future__ import annotations

import dataclasses
import time
from pathlib import Path
from typing import Any

from olcf_agent.artifacts import ArtifactStore
from olcf_agent.events import EventLog
from olcf_agent.files import append_jsonl
from olcf_agent.files import read_json
from olcf_agent.files import read_jsonl
from olcf_agent.files import write_json_atomic
from olcf_agent.jobs import JobMonitor
from olcf_agent.jobs import Scheduler
from olcf_agent.jobs import JobStore
from olcf_agent.langgraph_turn import TurnLimits
from olcf_agent.langgraph_turn import TurnRunner
from olcf_agent.langgraph_turn import active_jobs_payload
from olcf_agent.memory import MemoryStore
from olcf_agent.tools.runtime_tools import RuntimeTools
from olcf_agent.tools.runtime_tools import ToolExecutionState
from olcf_agent.tools.scheduler import scheduler_from_name
from olcf_agent.wake import Inbox
from olcf_agent.wake import WakeMessage
from olcf_agent.wake import build_wake_message


@dataclasses.dataclass(frozen=True)
class RuntimeConfig:
    run_dir: Path
    run_id: str
    system: str = "frontier"
    scheduler: str = "frontier"
    poll_interval_s: float = 30.0
    max_cycles: int = 0
    limits: TurnLimits = dataclasses.field(default_factory=TurnLimits)


class LoginAgentRuntime:
    def __init__(
        self,
        config: RuntimeConfig,
        *,
        turn_runner: TurnRunner,
        scheduler: Scheduler | None = None,
    ) -> None:
        self.config = config
        self.run_dir = config.run_dir
        self.event_log = EventLog(self.run_dir)
        self.inbox = Inbox(self.run_dir)
        self.job_store = JobStore(self.run_dir)
        self.memory_store = MemoryStore(self.run_dir)
        self.artifact_store = ArtifactStore(self.run_dir)
        self.scheduler = scheduler or scheduler_from_name(config.scheduler, self.run_dir)
        self.turn_runner = turn_runner
        self.processed_path = self.run_dir / "processed_messages.json"

    def initialize(self) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.memory_store.save(self.memory_store.load())
        self.job_store.save(self.job_store.load())
        write_json_atomic(self.run_dir / "artifacts.json", self.artifact_store.load())
        self._write_status("initialized")
        self.event_log.emit(
            "runtime_initialized",
            {
                "system": self.config.system,
                "scheduler": self.scheduler.name,
            },
        )

    def submit_user_message(self, content: str) -> WakeMessage:
        message = build_wake_message(sender="user", content=content)
        self.inbox.append(message)
        self.event_log.emit("wake_message_appended", message.to_dict())
        return message

    def processed_message_ids(self) -> set[str]:
        value = read_json(self.processed_path, [])
        if not isinstance(value, list):
            return set()
        return {str(item) for item in value}

    def mark_processed(self, message: WakeMessage) -> None:
        processed = sorted(self.processed_message_ids() | {message.message_id})
        write_json_atomic(self.processed_path, processed)

    def unprocessed_messages(self) -> list[WakeMessage]:
        processed = self.processed_message_ids()
        return [
            message
            for message in self.inbox.read()
            if message.message_id not in processed
        ]

    def build_state_packet(self, wake: WakeMessage) -> dict[str, Any]:
        messages = [message.to_dict() for message in self.inbox.read()]
        tool_results = read_jsonl(self.run_dir / "tool_results.jsonl")
        return {
            "current_wake": wake.to_dict(),
            "memory": self.memory_store.load(),
            "active_jobs": active_jobs_payload(self.job_store.active()),
            "recent_messages": messages[-self.config.limits.max_recent_messages :],
            "recent_tool_results": tool_results[
                -self.config.limits.max_recent_tool_results :
            ],
            "artifacts": self.artifact_store.load(),
        }

    def process_message(self, message: WakeMessage) -> None:
        self.event_log.emit("wake_started", message.to_dict())
        self._write_status("running_wake", current_message_id=message.message_id)
        tool_state = ToolExecutionState()
        tools = RuntimeTools(
            run_dir=self.run_dir,
            scheduler=self.scheduler,
            job_store=self.job_store,
            memory_store=self.memory_store,
            artifact_store=self.artifact_store,
            event_log=self.event_log,
            state=tool_state,
        )
        started = time.time()
        result = self.turn_runner.run_turn(
            wake=message,
            state_packet=self.build_state_packet(message),
            tools=tools,
            limits=self.config.limits,
        )
        elapsed = time.time() - started
        if result.tool_calls > self.config.limits.max_tool_calls_per_wake:
            self.event_log.emit(
                "wake_cutoff",
                {
                    "reason": "max_tool_calls_per_wake",
                    "tool_calls": result.tool_calls,
                },
            )
        if elapsed > self.config.limits.max_wall_time_per_wake_s:
            self.event_log.emit(
                "wake_cutoff",
                {
                    "reason": "max_wall_time_per_wake_s",
                    "elapsed_s": elapsed,
                },
            )
        append_jsonl(
            self.run_dir / "tool_results.jsonl",
            {
                "message_id": message.message_id,
                "summary": result.summary,
                "status": result.status,
                "tool_calls": result.tool_calls,
                "ended": result.ended,
            },
        )
        self.mark_processed(message)
        self.event_log.emit(
            "wake_finished",
            {
                "message_id": message.message_id,
                "status": result.status,
                "summary": result.summary,
                "tool_calls": result.tool_calls,
                "elapsed_s": elapsed,
            },
        )
        self._write_status("idle")

    def poll_jobs(self) -> None:
        monitor = JobMonitor(
            run_dir=self.run_dir,
            scheduler=self.scheduler,
            job_store=self.job_store,
            inbox=self.inbox,
            event_log=self.event_log,
        )
        monitor.poll_once()

    def run(self, *, query: str | None = None) -> int:
        self.initialize()
        if query:
            self.submit_user_message(query)
        self.event_log.emit("runtime_started", {"persistent": True})
        cycles = 0
        try:
            while True:
                cycles += 1
                self.poll_jobs()
                for message in self.unprocessed_messages():
                    self.process_message(message)
                self._write_status("idle")
                if self.config.max_cycles and cycles >= self.config.max_cycles:
                    break
                time.sleep(self.config.poll_interval_s)
        except KeyboardInterrupt:
            self.event_log.emit("runtime_interrupted", {"cycles": cycles})
        self.event_log.emit("runtime_stopped", {"cycles": cycles})
        self._write_status("stopped")
        return 0

    def _write_status(self, status: str, **extra: Any) -> None:
        payload = {
            "run_id": self.config.run_id,
            "status": status,
            "system": self.config.system,
            "scheduler": self.scheduler.name,
            "updated": time.time(),
            "active_jobs": len(self.job_store.active()),
            **extra,
        }
        write_json_atomic(self.run_dir / "status.json", payload)
