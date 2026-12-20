"""firestarter.api: typed results, typed errors, progress and cancel, no output.

The wire is the fake serial port from conftest; no hardware.
"""

from __future__ import annotations

import threading
from unittest.mock import Mock, patch

import pytest

from firestarter.api import (
    Chip,
    ChipIdResult,
    EraseUnsupportedError,
    FirmwareFrameVersionError,
    OperationCancelled,
    OperationFailedError,
    ProgrammerInfo,
    ProgrammerNotFoundError,
    Progress,
    RefusedError,
    Session,
)
from firestarter.api._config import SessionConfig
from firestarter.config import ConfigManager
from firestarter.database import EpromDatabase
from firestarter.eprom_operations import EpromOperator
from firestarter.hardware import HardwareManager, ProgrammerIdentity

from .conftest import connect_via, read_phase_frames

CHIP = Chip(
    name="TEST27C",
    data={"memory-size": 65536, "flags": 0, "algorithm": 7, "pin-count": 28},
    record={"manufacturer": "ACME"},
)


def _session(operator: EpromOperator | Mock | None = None, db=None) -> Session:
    config = ConfigManager()
    return Session.from_parts(
        config=config,
        db=db or EpromDatabase(skip_local_override=True),
        operator=operator or EpromOperator(config),
        hardware=HardwareManager(config),
        progress_bar=False,
    )


def _refuse(exc: BaseException):
    def _factory():
        raise exc

    return _factory


# --- read -----------------------------------------------------------------


def test_read_returns_the_bytes_and_prints_nothing(make_comm, fake_serial, capsys):
    payload = bytes(range(256)) * 4
    fake_serial.feed(b"".join(read_phase_frames(payload, chunk=256)))
    seen: list[Progress] = []

    with connect_via(make_comm) as sent:
        data = _session().read(CHIP, size=len(payload), on_progress=seen.append)

    assert data == payload
    assert sent[0]["memory-size"] == len(payload)
    assert seen and seen[-1].done == len(payload) == seen[-1].total
    assert seen[-1].operation == "read"
    out = capsys.readouterr()
    assert out.out == ""
    assert "Progress:" not in out.err


def test_read_from_an_address(make_comm, fake_serial):
    payload = b"\x11\x22\x33\x44"
    fake_serial.feed(b"".join(read_phase_frames(payload)))
    with connect_via(make_comm) as sent:
        data = _session().read(CHIP, address=0x100, size=4)
    assert data == payload
    assert sent[0]["address"] == 0x100
    assert sent[0]["memory-size"] == 0x104


def test_cancel_stops_the_read_and_closes_the_link(make_comm, fake_serial):
    payload = bytes(1024)
    fake_serial.feed(b"".join(read_phase_frames(payload, chunk=256)))
    cancel = threading.Event()
    operator = EpromOperator(ConfigManager())

    def on_progress(p: Progress) -> None:
        if p.done:
            cancel.set()

    with connect_via(make_comm), pytest.raises(OperationCancelled):
        _session(operator).read(
            CHIP, size=len(payload), on_progress=on_progress, cancel=cancel
        )
    assert operator.comm is None


def test_a_set_cancel_refuses_before_the_port_opens(make_comm):
    cancel = threading.Event()
    cancel.set()
    with connect_via(make_comm) as sent, pytest.raises(OperationCancelled):
        _session().read(CHIP, size=4, cancel=cancel)
    assert sent == []


def test_no_programmer_raises_with_the_cause():
    with connect_via(_refuse(ProgrammerNotFoundError("no port"))):
        with pytest.raises(OperationFailedError) as err:
            _session().read(CHIP, size=4)
    assert err.value.operation == "read"
    assert isinstance(err.value.cause, ProgrammerNotFoundError)


def test_a_negative_address_is_refused_before_the_port_opens(make_comm):
    with connect_via(make_comm) as sent, pytest.raises(RefusedError) as err:
        _session().read(CHIP, address=-1, size=4)
    assert "refused" in str(err.value)
    assert sent == []


# --- verify and blank check -------------------------------------------------


def test_verify_bytes_match(make_comm, fake_serial):
    payload = b"\x01\x02\x03\x04"
    fake_serial.feed(b"".join(read_phase_frames(payload)))
    with connect_via(make_comm):
        outcome = _session().verify(CHIP, payload)
    assert outcome.match
    assert outcome.result.compared == outcome.result.total == 4
    assert outcome.result.bad == 0


def test_verify_bytes_mismatch_gives_the_range(make_comm, fake_serial):
    payload = b"\x01\x02\x03\x04"
    fake_serial.feed(b"".join(read_phase_frames(b"\x01\x02\xff\x04")))
    with connect_via(make_comm):
        outcome = _session().verify(CHIP, payload, full=True)
    assert not outcome.match
    assert outcome.result.bad == 1
    assert outcome.result.ranges[0].start == 2


def test_verify_past_the_end_of_the_chip_is_refused(make_comm):
    with connect_via(make_comm) as sent, pytest.raises(RefusedError):
        _session().verify(CHIP, b"\x00" * 16, address=65536 - 8)
    assert sent == []


def test_verify_empty_data_is_refused(make_comm):
    with connect_via(make_comm), pytest.raises(RefusedError, match="empty"):
        _session().verify(CHIP, b"")


def test_blank_check_reports_not_blank(make_comm, fake_serial):
    fake_serial.feed(b"".join(read_phase_frames(b"\xff\xff\x00\xff")))
    with connect_via(make_comm):
        outcome = _session().blank_check(CHIP, size=4, full=True)
    assert not outcome.match
    assert outcome.result.ranges[0].start == 2


# --- erase ------------------------------------------------------------------


def test_erase_of_a_dip24_2816_part_is_unsupported():
    operator = Mock(spec=EpromOperator)
    chip = Chip(name="X2816", data=CHIP.data, record={"pin-map": "DIP24_2816"})
    with pytest.raises(EraseUnsupportedError):
        _session(operator).erase(chip)
    operator.erase_eprom.assert_not_called()


def test_sector_erase_with_blank_check_is_refused():
    operator = Mock(spec=EpromOperator)
    with pytest.raises(RefusedError):
        _session(operator).erase(CHIP, sector=0x10000, blank_check=True)
    operator.erase_eprom.assert_not_called()


def test_a_failed_erase_names_the_erase():
    operator = Mock(spec=EpromOperator)
    operator.erase_eprom.return_value = False
    with pytest.raises(OperationFailedError) as err:
        _session(operator).erase(CHIP)
    assert err.value.operation == "erase"


# --- chip ID ----------------------------------------------------------------


def test_chip_id_mismatch_lists_the_candidates():
    db = EpromDatabase(skip_local_override=True)
    chip = Session.from_parts(
        config=ConfigManager(),
        db=db,
        operator=Mock(spec=EpromOperator),
        hardware=Mock(spec=HardwareManager),
    ).chip("W27C512")
    known_id = next(c["chip-id"] for c in db.get_eproms() if c.get("chip-id"))
    operator = Mock(spec=EpromOperator)
    operator.check_eprom_id.return_value = (False, known_id)

    result = _session(operator, db).chip_id(chip)

    assert isinstance(result, ChipIdResult)
    assert not result.match
    assert result.detected == known_id
    assert result.candidates


def test_chip_id_match():
    operator = Mock(spec=EpromOperator)
    operator.check_eprom_id.return_value = (True, 0xDA08)
    result = _session(operator).chip_id(CHIP)
    assert result.match


# --- programmer -------------------------------------------------------------


def test_identify_parses_the_identity_and_the_revision():
    hardware = Mock(spec=HardwareManager)
    hardware.identify_programmer.return_value = ProgrammerIdentity(
        hw_revision="Rev 2.1 (override), Detected HW: Rev 2.0-class",
        fw_board_identity="3.3.2:uno",
    )
    session = Session.from_parts(
        config=SessionConfig(ConfigManager(), "/dev/ttyACM9"),
        db=Mock(),
        operator=Mock(spec=EpromOperator),
        hardware=hardware,
    )
    info = session.identify()
    assert info == ProgrammerInfo(
        port="/dev/ttyACM9",
        firmware_version="3.3.2",
        board="uno",
        hardware="Rev 2.1 (override), Detected HW: Rev 2.0-class",
        revision="Rev 2.1",
        detected="Rev 2.0-class",
        override=True,
    )


def test_identify_without_an_override():
    info = ProgrammerInfo.from_identity("p", "3.3.2:leonardo", "Rev 2.3")
    assert (info.revision, info.detected, info.override) == ("Rev 2.3", None, False)


def test_identify_raises_the_frame_version_error():
    error = FirmwareFrameVersionError("newer", firmware=3, host=2)
    with patch(
        "firestarter.hardware.SerialCommunicator.find_and_connect", side_effect=error
    ):
        with pytest.raises(FirmwareFrameVersionError) as err:
            Session("/dev/ttyACM9", db=Mock()).identify()
    assert (err.value.firmware, err.value.host) == (3, 2)


def test_identify_raises_when_no_firmware_answers():
    with patch(
        "firestarter.hardware.SerialCommunicator.find_and_connect",
        side_effect=ProgrammerNotFoundError("none"),
    ):
        with pytest.raises(ProgrammerNotFoundError):
            Session("/dev/ttyACM9", db=Mock()).identify()


# --- session config ---------------------------------------------------------


def test_a_given_port_is_used_alone_and_never_saved():
    base = ConfigManager()
    config = SessionConfig(base, "/dev/ttyACM7")
    assert config.get_value("port") == "/dev/ttyACM7"
    assert config.is_transient("port")
    config.remember_port("/dev/ttyACM7")
    assert base.get_value("port") is None


def test_a_found_port_is_kept_for_the_session_only():
    base = ConfigManager()
    config = SessionConfig(base)
    assert not config.is_transient("port")
    config.remember_port("/dev/ttyACM3")
    assert config.get_value("port") == "/dev/ttyACM3"
    assert base.get_value("port") is None


def test_persist_port_saves_the_found_port():
    base = ConfigManager()
    SessionConfig(base, persist_port=True).remember_port("/dev/ttyACM3")
    assert base.get_value("port") == "/dev/ttyACM3"


def test_two_sessions_keep_their_own_ports():
    a = SessionConfig(ConfigManager(), "/dev/ttyACM0")
    b = SessionConfig(ConfigManager(), "/dev/ttyACM1")
    assert (a.get_value("port"), b.get_value("port")) == (
        "/dev/ttyACM0",
        "/dev/ttyACM1",
    )


# --- database ---------------------------------------------------------------


def test_chip_resolves_from_the_database():
    session = _session()
    chip = session.chip("W27C512")
    assert chip.size == 65536
    assert chip.pins == 28
    assert chip.protocol
    assert session.search("27C512")
