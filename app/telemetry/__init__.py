"""Structured logging and telemetry setup."""

from __future__ import annotations

import logging
import sys
import uuid
from contextvars import ContextVar

from app.config import get_settings

# Context variable for trace/correlation IDs
trace_id_var: ContextVar[str] = ContextVar("trace_id", default="")


def new_trace_id() -> str:
    return uuid.uuid4().hex


class StructuredFormatter(logging.Formatter):
    """JSON-ish structured log formatter."""

    def format(self, record: logging.LogRecord) -> str:
        trace_id = trace_id_var.get("")
        base = (
            f'{{"timestamp":"{self.formatTime(record)}",'
            f'"level":"{record.levelname}",'
            f'"logger":"{record.name}",'
            f'"message":"{record.getMessage()}"'
        )
        if trace_id:
            base += f',"trace_id":"{trace_id}"'
        if record.exc_info and record.exc_info[1]:
            base += f',"exception":"{record.exc_info[1]}"'
        base += "}"
        return base


def setup_logging() -> None:
    settings = get_settings()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(StructuredFormatter())
    root = logging.getLogger()
    root.setLevel(settings.log_level.upper())
    root.handlers.clear()
    root.addHandler(handler)

    # Quiet down chatty 3rd-party loggers regardless of root level — these
    # spam tens of lines per request when DEBUG is on (telemetry polling at
    # ~1.5 s makes them unreadable).
    for noisy in (
        "httpx",
        "httpcore",
        "httpcore.http11",
        "httpcore.connection",
        "urllib3",
        "urllib3.connectionpool",
        "azure",
        "azure.identity",
        "azure.core",
        "azure.core.pipeline.policies.http_logging_policy",
        "msal",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
