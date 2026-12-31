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


def test_erase_of_a_0x0d_part_without_the_software_chip_erase_is_unsupported():
    operator = Mock(spec=EpromOperator)
    chip = Chip(name="X2816", data=CHIP.data, record={"protocol-id": 0x0D})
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


# --- write ------------------------------------------------------------------


def _connects(*serials):
    """A connect factory that gives each connect the next fake port."""
    from .conftest import comm_on

    queue = list(serials)
    return lambda: comm_on(queue.pop(0))


def _fake_port(frames):
    from .conftest import _FakeSerial

    port = _FakeSerial()
    for frame in frames:
        port.feed(frame)
    return port


def test_write_bytes_then_verify(capsys):
    from .conftest import write_success_frames

    payload = b"\xaa" * 8
    write_port = _fake_port(write_success_frames())
    read_port = _fake_port(read_phase_frames(payload))
    notices = []

    with connect_via(_connects(write_port, read_port)) as sent:
        result = _session().write(
            "AT28C256", payload, verify=True, on_notice=notices.append
        )

    assert result.verify is not None and result.verify.match
    assert result.timing and result.verify_timing
    from firestarter.constants import COMMAND_READ, COMMAND_WRITE

    assert [d["cmd"] for d in sent] == [COMMAND_WRITE, COMMAND_READ]
    assert capsys.readouterr().out == ""


def test_write_gives_the_pulse_notice():
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    notices = []
    _session(operator).write_file(
        "M27C512", "x.bin", pulse_us=500, on_notice=notices.append
    )
    assert [n.code for n in notices] == ["pulse-override"]
    assert operator.write_eprom.call_args.kwargs["pulse_us"] == 500


def test_write_skip_sdp_unlock_on_another_protocol_gives_a_notice():
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    notices = []
    result = _session(operator).write_file(
        "M27C512", "x.bin", skip_sdp_unlock=True, on_notice=notices.append
    )
    assert [n.code for n in notices] == ["skip-sdp-unlock-no-effect"]
    assert result.sdp_unlock_skipped


def test_write_with_a_negative_address_is_refused():
    operator = Mock(spec=EpromOperator)
    with pytest.raises(RefusedError):
        _session(operator).write_file("M27C512", "x.bin", address=-16)
    operator.write_eprom.assert_not_called()


def test_write_past_the_end_of_the_chip_is_refused(tmp_path):
    operator = Mock(spec=EpromOperator)
    data = tmp_path / "data.bin"
    data.write_bytes(b"\x00" * 16)
    with pytest.raises(RefusedError, match="declared size"):
        _session(operator).write_file("M27C512", str(data), address=0x10000 - 8)
    operator.write_eprom.assert_not_called()


def test_write_at_the_end_of_the_chip_is_refused(tmp_path):
    operator = Mock(spec=EpromOperator)
    data = tmp_path / "data.bin"
    data.write_bytes(b"\x00" * 16)
    with pytest.raises(RefusedError):
        _session(operator).write_file("M27C512", str(data), address=0x10000)
    operator.write_eprom.assert_not_called()


def test_write_inside_the_chip_from_an_address_is_allowed(tmp_path):
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    data = tmp_path / "data.bin"
    data.write_bytes(b"\x00" * 16)
    _session(operator).write_file("M27C512", str(data), address=0x10000 - 16)
    assert operator.write_eprom.call_args.kwargs["address_str"] == str(0x10000 - 16)


def test_write_from_zero_with_the_full_chip_length_is_allowed(tmp_path):
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    data = tmp_path / "data.bin"
    data.write_bytes(b"\x00" * 0x10000)
    _session(operator).write_file("M27C512", str(data), address=0)
    assert operator.write_eprom.call_args.kwargs["address_str"] == "0"


def test_write_from_zero_one_byte_over_the_chip_length_is_refused(tmp_path):
    operator = Mock(spec=EpromOperator)
    data = tmp_path / "data.bin"
    data.write_bytes(b"\x00" * 0x10001)
    with pytest.raises(RefusedError, match="declared size"):
        _session(operator).write_file("M27C512", str(data), address=0)
    operator.write_eprom.assert_not_called()


def test_write_of_a_missing_file_with_an_address_fails_as_without_one(tmp_path):
    missing = str(tmp_path / "nope.bin")
    for address in (None, 0x100):
        operator = Mock(spec=EpromOperator)
        operator.write_eprom.return_value = False
        with pytest.raises(OperationFailedError) as err:
            _session(operator).write_file("M27C512", missing, address=address)
        assert err.value.operation == "write"
        operator.write_eprom.assert_called_once()


def test_full_without_verify_is_refused():
    with pytest.raises(RefusedError):
        _session(Mock(spec=EpromOperator)).write_file("M27C512", "x.bin", full=True)


def test_a_pulse_out_of_range_is_refused():
    with pytest.raises(RefusedError):
        _session(Mock(spec=EpromOperator)).write_file("M27C512", "x", pulse_us=0)


def test_a_write_that_landed_without_the_sdp_ack_says_so():
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = False
    operator.last_write_attempt_verdict = 0
    with pytest.raises(OperationFailedError) as err:
        _session(operator).write_file("M27C512", "x.bin")
    assert err.value.landed and not err.value.transport


def test_a_write_with_no_programmer_is_a_transport_failure():
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = False
    operator.last_write_attempt_verdict = 2
    with pytest.raises(OperationFailedError) as err:
        _session(operator).write_file("M27C512", "x.bin")
    assert err.value.transport and not err.value.landed


def test_a_failed_read_back_is_a_verify_failure():
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    operator.verify_eprom.return_value = 2
    with pytest.raises(OperationFailedError) as err:
        _session(operator).write_file("M27C512", "x.bin", verify=True)
    assert err.value.operation == "verify" and err.value.landed


# --- RAM test ---------------------------------------------------------------


def _sram_name(db: EpromDatabase, non_volatile: bool) -> str:
    from firestarter import ram_test

    for row in db.get_eproms():
        name = row["name"]
        record = db.get_eprom(name) or {}
        if (
            ram_test.refusal_reason(record, name) is None
            and ram_test.is_non_volatile(record) == non_volatile
        ):
            try:
                Session.from_parts(
                    config=ConfigManager(),
                    db=db,
                    operator=Mock(spec=EpromOperator),
                    hardware=Mock(spec=HardwareManager),
                ).chip(name)
            except Exception:
                continue
            return name
    pytest.skip("no such RAM in the database")


def test_ram_test_refuses_an_eprom():
    operator = Mock(spec=EpromOperator)
    with pytest.raises(RefusedError):
        _session(operator).ram_test("M27C512")
    operator.ram_test.assert_not_called()


def test_ram_test_pass_and_the_non_volatile_notice():
    db = EpromDatabase(skip_local_override=True)
    operator = Mock(spec=EpromOperator)
    operator.ram_test.return_value = (True, None, None)
    notices = []
    result = _session(operator, db).ram_test(
        _sram_name(db, non_volatile=True), on_notice=notices.append
    )
    assert result.passed and result.size
    assert [n.code for n in notices] == ["ram-test-overwrites"]


def test_ram_test_that_cannot_finish_raises():
    db = EpromDatabase(skip_local_override=True)
    operator = Mock(spec=EpromOperator)
    operator.ram_test.return_value = (False, None, "no response")
    with pytest.raises(OperationFailedError, match="did not complete"):
        _session(operator, db).ram_test(_sram_name(db, non_volatile=False))


# --- hardware ---------------------------------------------------------------


def _hw_session(hardware: Mock) -> Session:
    return Session.from_parts(
        config=ConfigManager(),
        db=Mock(),
        operator=Mock(spec=EpromOperator),
        hardware=hardware,
    )


def test_calibrate_stores_and_reads_back():
    from firestarter.api import Calibration

    hardware = Mock(spec=HardwareManager)
    hardware.read_calibration.side_effect = [
        {"r1": 1, "r2": 2, "bandgap_mv": 1100, "bandgap_adc": 225},
        {"r1": 1, "r2": 2, "bandgap_mv": 1118, "bandgap_adc": 225},
    ]
    hardware.set_bandgap_mv.return_value = True
    change = _hw_session(hardware).calibrate(5.09)
    assert change.bandgap_mv == 1118  # 5090 mV * 225 / 1024
    assert change.after == Calibration(1, 2, 1118, 225)
    hardware.set_bandgap_mv.assert_called_once_with(1118)


def test_calibrate_refuses_a_board_without_bandgap_calibration():
    hardware = Mock(spec=HardwareManager)
    hardware.read_calibration.return_value = {
        "r1": 1,
        "r2": 2,
        "bandgap_mv": 1100,
        "bandgap_adc": 0,
    }
    with pytest.raises(RefusedError, match="no bandgap calibration"):
        _hw_session(hardware).calibrate(5.0)
    hardware.set_bandgap_mv.assert_not_called()


def test_calibrate_refuses_a_reading_that_does_not_fit():
    hardware = Mock(spec=HardwareManager)
    hardware.read_calibration.return_value = {
        "r1": 1,
        "r2": 2,
        "bandgap_mv": 1100,
        "bandgap_adc": 225,
    }
    with pytest.raises(RefusedError, match="refused"):
        _hw_session(hardware).calibrate(9.9)


def test_a_calibration_that_was_not_stored_raises():
    hardware = Mock(spec=HardwareManager)
    hardware.read_calibration.side_effect = [
        {"r1": 1, "r2": 2, "bandgap_mv": 1100, "bandgap_adc": 225},
        {"r1": 1, "r2": 2, "bandgap_mv": 1100, "bandgap_adc": 225},
    ]
    hardware.set_bandgap_mv.return_value = True
    with pytest.raises(OperationFailedError, match="not stored"):
        _hw_session(hardware).calibrate(5.09)


@pytest.mark.parametrize(
    ("override", "code", "name"),
    [(0xFF, None, None), (4, 4, "Rev 2.2"), (0, 0, "Rev 0")],
)
def test_hardware_config_gives_the_override_and_the_calibration(override, code, name):
    from firestarter.api import Calibration, HardwareConfig

    hardware = Mock(spec=HardwareManager)
    hardware.read_hardware_config.return_value = {
        "r1": 270000,
        "r2": 44000,
        "override": override,
        "bandgap_mv": 1083,
        "bandgap_adc": 206,
    }
    config = _hw_session(hardware).hardware_config()
    assert config == HardwareConfig(code, Calibration(270000, 44000, 1083, 206))
    assert config.revision_override_name == name


def test_hardware_config_that_cannot_be_read_raises():
    hardware = Mock(spec=HardwareManager)
    hardware.read_hardware_config.return_value = None
    hardware.last_error = None
    with pytest.raises(OperationFailedError, match="hardware configuration"):
        _hw_session(hardware).hardware_config()


def test_the_override_names_and_ranges_match_the_firmware_bands():
    from firestarter.api import R1_RANGE, R2_RANGE, REVISION_OVERRIDES
    from firestarter.hardware import _config_value_refusal

    for code in REVISION_OVERRIDES:
        assert _config_value_refusal(code, None, None) is None
    assert _config_value_refusal(max(REVISION_OVERRIDES) + 1, None, None)
    for low, high in (R1_RANGE, R2_RANGE):
        assert low < high
    assert _config_value_refusal(None, R1_RANGE[0], R2_RANGE[1]) is None
    assert _config_value_refusal(None, R1_RANGE[0] - 1, None)
    assert _config_value_refusal(None, None, R2_RANGE[1] + 1)


def test_set_hardware_config_refuses_a_bad_revision():
    hardware = Mock(spec=HardwareManager)
    with pytest.raises(RefusedError):
        _hw_session(hardware).set_hardware_config(revision=9)
    hardware.set_hardware_config.assert_not_called()


def test_read_voltage_gives_samples_and_passes_cancel():
    from firestarter.api import VoltageSample

    hardware = Mock(spec=HardwareManager)
    cancel = threading.Event()

    def monitor(rail, on_sample, cancel=None, timeout_seconds=None):
        on_sample(12500, 5010)
        assert cancel is not None and not cancel()
        return True

    hardware.monitor_voltage.side_effect = monitor
    samples = []
    _hw_session(hardware).read_voltage("VPP", samples.append, cancel=cancel)
    assert samples == [VoltageSample("VPP", 12500, 5010)]


def test_a_failed_voltage_read_raises_with_the_cause():
    from firestarter.exceptions import HardwareOperationError

    hardware = Mock(spec=HardwareManager)
    hardware.monitor_voltage.return_value = False
    hardware.last_error = HardwareOperationError("no ready")
    with pytest.raises(OperationFailedError) as err:
        _hw_session(hardware).read_voltage("VPE", print)
    assert isinstance(err.value.cause, HardwareOperationError)


def test_cli_write_with_a_negative_address_exits_2(tmp_path):
    """The write refusal is the same as read, verify and blank: exit 2 with
    the text on stdout, before the port opens."""
    from click.testing import CliRunner

    from firestarter.cli_handlers import cli

    from .conftest import make_app_context

    image = tmp_path / "in.bin"
    image.write_bytes(b"\x00" * 16)
    operator = Mock(spec=EpromOperator)
    app = make_app_context(eprom_operator=operator)
    result = CliRunner().invoke(
        cli, ["write", "M27C512", str(image), "-a", "-0x10"], obj=app
    )
    assert result.exit_code == 2
    assert "is negative" in result.output
    operator.write_eprom.assert_not_called()


# --- firmware ---------------------------------------------------------------


def _release_newer_than(current: str) -> str:
    """A release of this host's feature version, newer than `current`."""
    import firestarter

    major, minor = firestarter.__version__.split(".")[:2]
    return f"{major}.{minor}.99"


@pytest.fixture
def fw_board(monkeypatch):
    """A Uno with firmware X.Y.0 on /dev/ttyACM9 and a newer release; the
    console must never be asked."""
    import firestarter
    from firestarter import firmware

    major, minor = firestarter.__version__.split(".")[:2]
    current = f"{major}.{minor}.0"
    monkeypatch.setattr(
        firmware.FirmwareManager,
        "check_current_firmware",
        lambda self, **kw: ("/dev/ttyACM9", current, "uno"),
    )
    latest = _release_newer_than(current)
    monkeypatch.setattr(
        firmware.FirmwareManager,
        "fetch_release_info",
        lambda self, **kw: (latest, "https://example.invalid/fw.hex"),
    )
    # the same on every machine: an avrdude is "found", none is looked up or downloaded
    monkeypatch.setattr(
        firmware.FirmwareManager,
        "_ensure_avrdude",
        lambda self, override: "/usr/bin/avrdude",
    )
    installs = []
    monkeypatch.setattr(
        firmware.FirmwareManager,
        "_download_firmware_file",
        lambda self, url: None,
    )
    monkeypatch.setattr(
        firmware.FirmwareManager,
        "_install_firmware",
        lambda self, **kw: installs.append(kw) or True,
    )

    def no_console(*args, **kwargs):
        raise AssertionError("the console was asked")

    monkeypatch.setattr(firmware.Confirm, "ask", no_console)
    monkeypatch.setattr(firmware.IntPrompt, "ask", no_console)
    return current, latest, installs


def test_update_firmware_declines_by_default(fw_board):
    current, latest, installs = fw_board
    result = Session("/dev/ttyACM9", db=Mock()).update_firmware()
    assert result.outcome == "declined"
    assert (result.current_version, result.latest_version) == (current, latest)
    assert result.board == "uno"
    assert installs == []


def test_update_firmware_asks_the_confirm_callback(fw_board):
    asked = []
    Session("/dev/ttyACM9", db=Mock()).update_firmware(
        confirm=lambda q: asked.append(q) or False
    )
    assert len(asked) == 1 and "Update now?" in asked[0]


def test_a_failed_download_raises_with_the_reason(fw_board):
    with pytest.raises(OperationFailedError, match="download failed") as err:
        Session("/dev/ttyACM9", db=Mock()).update_firmware(install=True)
    assert err.value.operation == "firmware update"


def test_a_bad_firmware_version_is_refused():
    fm = Mock()
    session = _session()
    session.firmware = fm
    with pytest.raises(RefusedError):
        session.update_firmware(version="latest")
    fm.manage_firmware_update.assert_not_called()


def test_an_unknown_board_is_refused():
    session = _session()
    session.firmware = Mock()
    with pytest.raises(RefusedError):
        session.update_firmware(board="nano")


def test_a_release_of_a_newer_feature_version_is_refused_first():
    from firestarter.exceptions import FirmwareReleaseRefusedError

    session = _session()
    session.firmware = Mock()
    with pytest.raises(FirmwareReleaseRefusedError):
        session.update_firmware(version="9.9.0")
    session.firmware.manage_firmware_update.assert_not_called()


def test_choose_picks_the_board_when_several_are_attached(monkeypatch):
    from firestarter import firmware, usb_boards

    targets = [
        usb_boards.Target("/dev/ttyACM0", usb_boards.KIND_FIRESTARTER, "a"),
        usb_boards.Target("/dev/ttyACM1", usb_boards.KIND_FIRESTARTER, "b"),
    ]
    monkeypatch.setattr(usb_boards, "list_targets", lambda **kw: list(targets))
    monkeypatch.setattr(
        firmware.FirmwareManager,
        "check_current_firmware",
        lambda self, **kw: (None, None, None),
    )
    asked = []

    def choose(question, offered, default):
        asked.append([t.port for t in offered])
        return None  # no answer

    with pytest.raises(OperationFailedError, match="No board was chosen"):
        Session(db=Mock()).update_firmware(choose=choose)
    assert asked == [["/dev/ttyACM0", "/dev/ttyACM1"]]


def test_releases_raise_when_the_list_cannot_be_read():
    session = _session()
    session.firmware = Mock()
    session.firmware.list_releases.return_value = None
    with pytest.raises(OperationFailedError):
        session.releases()
