"""Wake-message schema and inbox helpers."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

from olcf_agent.files import append_jsonl
from olcf_agent.files import read_jsonl
from olcf_agent.ids import new_id
from olcf_agent.ids import now_s


@dataclasses.dataclass(frozen=True)
class WakeMessage:
    message_id: str
    sender: str
    recipient: str
    content: str
    refs: dict[str, Any]
    timestamp: float

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "WakeMessage":
        missing = [
            key
            for key in ("message_id", "sender", "recipient", "content", "timestamp")
            if key not in value
        ]
        if missing:
            raise ValueError(f"wake message missing required field(s): {missing}")
        refs = value.get("refs") or {}
        if not isinstance(refs, dict):
            raise ValueError("wake message refs must be an object")
        return cls(
            message_id=str(value["message_id"]),
            sender=str(value["sender"]),
            recipient=str(value["recipient"]),
            content=str(value["content"]),
            refs=refs,
            timestamp=float(value["timestamp"]),
        )

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


def build_wake_message(
    *,
    sender: str,
    recipient: str = "agent",
    content: str,
    refs: dict[str, Any] | None = None,
) -> WakeMessage:
    return WakeMessage(
        message_id=new_id("msg"),
        sender=sender,
        recipient=recipient,
        content=content,
        refs=refs or {},
        timestamp=now_s(),
    )


class Inbox:
    """Append-only wake-message inbox."""

    def __init__(self, run_dir: Path) -> None:
        self.path = run_dir / "inbox.jsonl"

    def append(self, message: WakeMessage) -> None:
        append_jsonl(self.path, message.to_dict())

    def read(self) -> list[WakeMessage]:
        messages = []
        for record in read_jsonl(self.path):
            try:
                messages.append(WakeMessage.from_dict(record))
            except ValueError:
                continue
        return messages
