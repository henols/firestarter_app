"""The package log, delivered to a callback: for a UI that shows a debug view.

Every package logger (`SerialComm`, `RURP`, `EpromOperator`, ...) reaches the root logger, so one
root handler receives the host side and the firmware messages. Nothing is printed.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

__all__ = ["LogLine", "capture_log"]


@dataclass(frozen=True)
class LogLine:
    """One log record.

    `level` is "debug", "info", "warning" or "error" (a critical record is "error"). `source` is
    the logger name, for example "SerialComm". `time` is the record time (`time.time()` scale).
    """

    level: str
    source: str
    text: str
    time: float


def _level(levelno: int) -> str:
    if levelno >= logging.ERROR:
        return "error"
    if levelno >= logging.WARNING:
        return "warning"
    if levelno >= logging.INFO:
        return "info"
    return "debug"


class _CallbackHandler(logging.Handler):
    def __init__(self, on_line: Callable[[LogLine], None]) -> None:
        super().__init__(logging.DEBUG)
        self._on_line = on_line

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = LogLine(
                _level(record.levelno), record.name, record.getMessage(), record.created
            )
            self._on_line(line)
        except Exception:
            self.handleError(record)


_lock = threading.Lock()
_handlers: list[_CallbackHandler] = []
_saved_level = logging.WARNING  # the root level before the first capture


def capture_log(on_line: Callable[[LogLine], None]) -> Callable[[], None]:
    """Send every package log record, debug included, to `on_line` until the returned function is
    called.

    The root logger is set to DEBUG while a capture is attached; when the last one is detached,
    the root level goes back to what it was before the first. `on_line` is called in the thread
    that logs, which can be an operation's worker thread. Calling `detach()` again does nothing.
    """
    global _saved_level
    root = logging.getLogger()
    handler = _CallbackHandler(on_line)
    with _lock:
        if not _handlers:
            _saved_level = root.level
        _handlers.append(handler)
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)

    def detach() -> None:
        with _lock:
            if handler not in _handlers:
                return
            _handlers.remove(handler)
            root.removeHandler(handler)
            if not _handlers:
                root.setLevel(_saved_level)

    return detach
