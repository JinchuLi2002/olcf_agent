"""Identifiers and time helpers."""

from __future__ import annotations

import time
import uuid


def now_s() -> float:
    return time.time()


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4()}"
