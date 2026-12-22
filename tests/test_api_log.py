"""`firestarter.api.capture_log` and `Session(verbose=True)`."""

from __future__ import annotations

import logging
import threading
from unittest.mock import Mock

import pytest

from firestarter.api import Chip, LogLine, Session, capture_log
from firestarter.config import ConfigManager
from firestarter.constants import FLAG_VERBOSE
from firestarter.database import EpromDatabase
from firestarter.eprom_operations import EpromOperator
from firestarter.hardware import HardwareManager

CHIP = Chip(
    name="TEST27C",
    data={"memory-size": 16, "flags": 0, "algorithm": 7, "pin-count": 28},
    record={"manufacturer": "ACME"},
)


@pytest.fixture
def root_level():
    root = logging.getLogger()
    before = root.level
    root.setLevel(logging.WARNING)
    yield root
    root.setLevel(before)


def test_a_debug_record_arrives_as_a_line(root_level) -> None:
    lines: list[LogLine] = []
    detach = capture_log(lines.append)
    try:
        assert root_level.level == logging.DEBUG
        logging.getLogger("SerialComm").debug("sent %d bytes", 58)
        logging.getLogger("RURP").warning("VPP low")
        logging.getLogger("Firestarter").critical("gone")
    finally:
        detach()
    assert [(x.level, x.source, x.text) for x in lines] == [
        ("debug", "SerialComm", "sent 58 bytes"),
        ("warning", "RURP", "VPP low"),
        ("error", "Firestarter", "gone"),
    ]
    assert all(x.time > 0 for x in lines)


def test_a_record_from_another_thread_arrives(root_level) -> None:
    lines: list[LogLine] = []
    detach = capture_log(lines.append)
    try:
        t = threading.Thread(
            target=lambda: logging.getLogger("EpromOperator").info("worker")
        )
        t.start()
        t.join()
    finally:
        detach()
    assert [x.text for x in lines] == ["worker"]


def test_detach_stops_the_lines_and_restores_the_root(root_level) -> None:
    handlers = list(root_level.handlers)
    lines: list[LogLine] = []
    first = capture_log(lines.append)
    second = capture_log(lines.append)
    first()
    assert root_level.level == logging.DEBUG  # the second capture is still attached
    second()
    second()  # a second detach does nothing
    assert root_level.level == logging.WARNING
    assert root_level.handlers == handlers
    logging.getLogger("SerialComm").warning("after")
    assert lines == []


def test_a_failing_callback_does_not_break_the_logging(root_level, monkeypatch) -> None:
    monkeypatch.setattr(logging, "raiseExceptions", False)

    def boom(_line: LogLine) -> None:
        raise RuntimeError("no")

    detach = capture_log(boom)
    try:
        logging.getLogger("SerialComm").debug("x")  # no exception reaches the caller
    finally:
        detach()


def _session(operator: Mock, verbose: bool) -> Session:
    config = ConfigManager()
    return Session.from_parts(
        config=config,
        db=EpromDatabase(skip_local_override=True),
        operator=operator,
        hardware=HardwareManager(config),
        progress_bar=False,
        verbose=verbose,
    )


@pytest.mark.parametrize("verbose", [True, False])
def test_a_verbose_session_sets_the_firmware_verbose_flag(verbose: bool) -> None:
    operator = Mock(spec=EpromOperator)
    operator.read_eprom_bytes.return_value = b"\xff" * 16
    operator.write_eprom.return_value = True
    session = _session(operator, verbose)
    session.read(CHIP)
    flags = operator.read_eprom_bytes.call_args.kwargs["operation_flags"]
    assert bool(flags & FLAG_VERBOSE) is verbose
    session.write_file(CHIP, "x.bin")
    flags = operator.write_eprom.call_args.kwargs["operation_flags"]
    assert bool(flags & FLAG_VERBOSE) is verbose


def test_a_session_is_not_verbose_by_default() -> None:
    assert (
        Session("/dev/null-port", db=EpromDatabase(skip_local_override=True)).verbose
        is False
    )
