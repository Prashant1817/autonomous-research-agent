"""Structured Python logging and in-memory execution log collection for UI display."""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


_SECRET_PATTERN = re.compile(r"(sk-[A-Za-z0-9_\-]{12,}|AIza[A-Za-z0-9_\-]{20,})")


def redact_secrets(text: str) -> str:
    """Mask accidental API key appearances in log messages."""
    return _SECRET_PATTERN.sub("[REDACTED_KEY]", text)


@dataclass(slots=True)
class ExecutionLogEntry:
    """A single structured log entry suitable for rendering in the Streamlit UI."""

    timestamp: str
    level: str
    stage: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize log entry to a JSON-safe dictionary."""
        return {
            "timestamp": self.timestamp,
            "level": self.level,
            "stage": self.stage,
            "message": self.message,
            "details": self.details,
        }


class ExecutionLogStore:
    """Thread-safe container capturing visible agent execution logs."""

    def __init__(self) -> None:
        self._entries: list[ExecutionLogEntry] = []
        self._lock = threading.Lock()

    def add(
        self,
        level: str,
        stage: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> ExecutionLogEntry:
        """Append a sanitized log entry."""
        entry = ExecutionLogEntry(
            timestamp=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
            level=level.upper(),
            stage=stage,
            message=redact_secrets(message),
            details=details or {},
        )
        with self._lock:
            self._entries.append(entry)
        return entry

    def get_entries(self) -> list[ExecutionLogEntry]:
        """Return a snapshot copy of all log entries."""
        with self._lock:
            return list(self._entries)

    def format_lines(self) -> list[str]:
        """Return human-readable log lines."""
        return [
            f"[{e.timestamp}] [{e.level}] [{e.stage}] {e.message}"
            for e in self.get_entries()
        ]


class _StoreHandler(logging.Handler):
    """Forward standard Python logger records into an ExecutionLogStore."""

    def __init__(self, store: ExecutionLogStore) -> None:
        super().__init__()
        self.store = store

    def emit(self, record: logging.LogRecord) -> None:
        stage = getattr(record, "stage", record.name)
        details = getattr(record, "details", {})
        try:
            msg = self.format(record)
        except Exception:
            msg = record.getMessage()
        self.store.add(
            level=record.levelname,
            stage=str(stage),
            message=msg,
            details=details if isinstance(details, dict) else {},
        )


def setup_logger(
    name: str = "research_agent",
    level: str = "INFO",
    log_store: ExecutionLogStore | None = None,
) -> logging.Logger:
    """Configure a Python logger with console formatting and optional UI store capture."""
    logger = logging.getLogger(name)
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(numeric_level)
    logger.propagate = False

    # Clear existing handlers on reconfiguration so repeated runs stay clean
    logger.handlers.clear()

    console_handler = logging.StreamHandler()
    console_handler.setLevel(numeric_level)
    console_handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s")
    )
    logger.addHandler(console_handler)

    if log_store is not None:
        store_handler = _StoreHandler(log_store)
        store_handler.setLevel(numeric_level)
        store_handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(store_handler)

    return logger
