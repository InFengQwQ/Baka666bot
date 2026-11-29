from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class WebTaskContext:
    task_id: str
    api_base: str
    worker_token: str


current_web_task: ContextVar[WebTaskContext | None] = ContextVar(
    "baka666_web_task",
    default=None,
)
