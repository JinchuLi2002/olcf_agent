from __future__ import annotations

import pytest

from olcf_agent.wake import WakeMessage
from olcf_agent.wake import build_wake_message


def test_build_wake_message_round_trips() -> None:
    message = build_wake_message(
        sender="user",
        content="run analysis",
        refs={"dataset": "x"},
    )

    loaded = WakeMessage.from_dict(message.to_dict())

    assert loaded.sender == "user"
    assert loaded.recipient == "agent"
    assert loaded.content == "run analysis"
    assert loaded.refs == {"dataset": "x"}


def test_wake_message_requires_core_fields() -> None:
    with pytest.raises(ValueError):
        WakeMessage.from_dict({"sender": "user"})
