"""Phase 42 / ERR-03 coverage lift for ``HardwareManager`` READ-SIDE voltage
methods (D-14.5).

SAFETY BOUNDARY: this file does NOT exercise ``set_vpp_voltage`` or
``set_vpe_voltage`` — those engage the VPP regulator (12V) on real hardware
and have no safe coverage path. Their low coverage is a deliberate safety
posture, not a coverage hole. v1.9 RCA may surface a way to cover them
safely; that work is explicitly out of v1.8 scope.

Test pattern: ``connect_via`` makes ``SerialCommunicator.find_and_connect``
return a communicator wired to ``fake_serial``; feed the wire frames the
firmware would emit.
"""

import logging
import struct
from unittest.mock import Mock

import pytest

from firestarter.config import ConfigManager
from firestarter.constants import COMMAND_READ_VPE
from firestarter.frame_parser import Response
from firestarter.hardware import HardwareManager
from firestarter.messages import (
    MSG_DATA_VPE_MV,
    MSG_DATA_VPP_MV,
    MSG_END_DONE,
    MSG_ERR_UNKNOWN_CMD,
)

from .conftest import build_frame, connect_via


def _ok_frame_bytes() -> bytes:
    """A text-line 'OK: ...' frame the SerialCommunicator parser will see."""
    return b"OK: ready\n"


def _error_frame_bytes() -> bytes:
    """A text-line 'ERROR: ...' frame the parser will surface as a failure path."""
    return b"ERROR: simulated\n"


@pytest.fixture
def hw_config() -> ConfigManager:
    """The ConfigManager of the isolated, empty test config directory."""
    return ConfigManager()


def _refuse(exc: Exception):
    """A connect factory that raises `exc`, as find_and_connect does."""

    def _factory():
        raise exc

    return _factory


def test_get_hardware_revision_happy_path(hw_config, make_comm, fake_serial) -> None:
    """get_hardware_revision succeeds when find_and_connect returns a comm
    that yields an OK ack frame."""
    fake_serial.feed(_ok_frame_bytes())  # The expect_ack() inside picks this up
    fake_serial.feed(MSG_END_DONE.to_bytes(1, "big"))  # any trailing byte is fine
    hw = HardwareManager(hw_config)
    with connect_via(make_comm):
        ok = hw.get_hardware_revision()
    assert ok is True


def test_get_hardware_revision_failure_path(hw_config, make_comm, fake_serial) -> None:
    """get_hardware_revision returns False when find_and_connect raises
    a transport-level error."""
    from firestarter.exceptions import ProgrammerNotFoundError

    hw = HardwareManager(hw_config)
    with connect_via(_refuse(ProgrammerNotFoundError("no port"))):
        ok = hw.get_hardware_revision()
    assert ok is False


def test_read_programmer_identity_happy_path_harvests_the_identity_verbatim(
    hw_config, make_comm, fake_serial
) -> None:
    """PROV-01: read_programmer_identity() returns a ProgrammerIdentity whose
    fw_board_identity is exactly the string comm.firmware_identity carried
    off the connect ack, and whose hw_revision is the CMD_HW_VERSION ack
    message -- read by field name (D-03), never positional unpacking."""
    fake_serial.feed(_ok_frame_bytes())  # the expect_ack() inside picks this up
    fake_serial.feed(MSG_END_DONE.to_bytes(1, "big"))  # any trailing byte is fine
    comm = make_comm()
    # make_comm() sets firmware_identity = None by default (fail-closed) --
    # a populated leg must set it explicitly.
    comm.firmware_identity = "3.0.0b19:leonardo"

    hw = HardwareManager(hw_config)
    with connect_via(lambda: comm):
        identity = hw.read_programmer_identity()

    assert identity.fw_board_identity == "3.0.0b19:leonardo"
    assert identity.hw_revision == "ready"


def test_read_programmer_identity_opens_one_connection_and_disconnects_once(
    hw_config, make_comm, fake_serial
) -> None:
    """PROV-02: exactly one find_and_connect and one disconnect() per call --
    asserted mechanically, not argued from reading the source. There is no
    EpromOperator anywhere in this test's graph at all -- that absence IS
    the SAFE-02 property this test pins: read_programmer_identity() writes
    no attribute onto any operator, because none exists here to write onto."""
    fake_serial.feed(_ok_frame_bytes())
    fake_serial.feed(MSG_END_DONE.to_bytes(1, "big"))
    comm = make_comm()
    comm.firmware_identity = "3.0.0b19:leonardo"
    # comm is a REAL SerialCommunicator, so its disconnect
    # is not itself a mock -- wrap it so the call can be asserted on.
    comm.disconnect = Mock(wraps=comm.disconnect)

    hw = HardwareManager(hw_config)
    with connect_via(lambda: comm) as captured:
        hw.read_programmer_identity()

    assert len(captured) == 1
    comm.disconnect.assert_called_once()


def test_read_programmer_identity_default_comm_yields_the_absent_case(
    hw_config, make_comm, fake_serial
) -> None:
    """With the default make_comm() (firmware_identity left at its
    fail-closed None default) and an OK ack, the result carries the ack
    message as hw_revision and None as fw_board_identity -- the shape a
    board predating the CAP-02 identity tail would produce. The free leg
    the fixture default gives (147-PATTERNS.md)."""
    fake_serial.feed(_ok_frame_bytes())
    fake_serial.feed(MSG_END_DONE.to_bytes(1, "big"))
    hw = HardwareManager(hw_config)
    with connect_via(make_comm):
        identity = hw.read_programmer_identity()

    assert identity.hw_revision == "ready"
    assert identity.fw_board_identity is None


def test_read_programmer_identity_revision_fails_but_identity_survives(
    hw_config, make_comm, fake_serial
) -> None:
    """D-04 leg 1: an ERROR revision ack still returns the identity that was
    harvested off the connect ack before the revision command was even
    dispatched. Not a hypothetical: a board built without HARDWARE_REVISION
    answers MSG_ERR_UNKNOWN_CMD to CMD_HW_VERSION while its setup ack
    already carried a good identity (confirmed in firmware source, RESEARCH
    F-16) -- and those non-standard boards are exactly the ones a triager
    most needs to identify."""
    fake_serial.feed(_error_frame_bytes())  # revision ack fails
    comm = make_comm()
    comm.firmware_identity = "3.0.0b19:leonardo"

    hw = HardwareManager(hw_config)
    with connect_via(lambda: comm):
        identity = hw.read_programmer_identity()

    assert identity.hw_revision is None
    assert identity.fw_board_identity == "3.0.0b19:leonardo"


@pytest.mark.parametrize("exc_name", ["ProgrammerNotFoundError", "SerialTimeoutError"])
def test_read_programmer_identity_transport_error_returns_both_absent(
    hw_config, exc_name: str
) -> None:
    """D-04 leg 2 / F-17: when find_and_connect itself raises -- either a
    ProgrammerNotFoundError or a SerialTimeoutError, both caught by the same
    three-exception clause read_programmer_identity shares with
    get_hardware_revision -- the call returns a ProgrammerIdentity with BOTH
    fields None. Asserted as `is not None` on the returned object itself:
    the pre-existing contract returned a bare None here, and every
    Mock(spec=HardwareManager) double would silently accept that swap."""
    import firestarter.exceptions as exceptions_mod

    exc_cls = getattr(exceptions_mod, exc_name)

    hw = HardwareManager(hw_config)
    with connect_via(_refuse(exc_cls("transport failure"))):
        identity = hw.read_programmer_identity()

    assert identity is not None
    assert identity.hw_revision is None
    assert identity.fw_board_identity is None


def test_read_programmer_identity_transport_error_after_harvest_keeps_the_identity(
    hw_config, make_comm, fake_serial
) -> None:
    """Distinguishes 'failed before the harvest' from 'failed after it': the
    identity is read off comm.firmware_identity BEFORE comm.expect_ack() is
    called, so a SerialTimeoutError raised by the ack call itself still
    returns the already-harvested identity string -- proving the
    harvest-before-teardown ordering is load-bearing, not incidental. The
    finally-block disconnect() still runs; the exception path does not skip
    teardown."""
    from firestarter.exceptions import SerialTimeoutError

    comm = make_comm()
    comm.firmware_identity = "3.0.0b19:leonardo"
    comm.expect_ack = Mock(side_effect=SerialTimeoutError("ack timed out"))
    comm.disconnect = Mock(wraps=comm.disconnect)

    hw = HardwareManager(hw_config)
    with connect_via(lambda: comm):
        identity = hw.read_programmer_identity()

    assert identity.hw_revision is None
    assert identity.fw_board_identity == "3.0.0b19:leonardo"
    comm.disconnect.assert_called_once()


def test_read_programmer_identity_scrub_keeps_a_mangled_identity_visibly_faulty(
    hw_config, make_comm, fake_serial
) -> None:
    """D-07: serial_comm.py's errors="replace" decode can yield U+FFFD on a
    corrupt ack, and that value reaches a public GitHub issue body via
    submit.py. A mangled identity must stay visible as evidence of a
    transport fault -- never silently converted to the unknown marker."""
    from firestarter.diagnostic_report import NOT_REPORTED

    fake_serial.feed(_ok_frame_bytes())
    fake_serial.feed(MSG_END_DONE.to_bytes(1, "big"))
    comm = make_comm()
    comm.firmware_identity = "3.0.0b19:leonar�o"  # one byte mangled

    hw = HardwareManager(hw_config)
    with connect_via(lambda: comm):
        identity = hw.read_programmer_identity()

    assert identity.fw_board_identity is not None
    assert identity.fw_board_identity != NOT_REPORTED
    assert all("\x20" <= c <= "\x7e" for c in identity.fw_board_identity)
    assert identity.fw_board_identity.startswith("3.0.0b19")


def test_read_programmer_identity_scrub_collapses_an_empty_identity_to_absent(
    hw_config, make_comm, fake_serial
) -> None:
    """D-07 / P-8: an empty identity is the value a zero-length CAP-02 tail
    decodes to. This is a locked planner decision (RESEARCH Open Question 3,
    resolved in favour of collapsing): an identity with no printable content
    carries no evidence to preserve, and an empty value must not be allowed
    to reach a render, where a blank cell is precisely what PROV-05
    forbids -- so it collapses to None. A companion case in the same test
    pins the OTHER direction: an all-non-printable identity does NOT
    collapse -- it becomes a non-empty substituted string -- so the two
    cases stay distinguishable and the collapse cannot creep wider."""
    fake_serial.feed(_ok_frame_bytes())
    fake_serial.feed(MSG_END_DONE.to_bytes(1, "big"))
    comm = make_comm()
    comm.firmware_identity = ""

    hw = HardwareManager(hw_config)
    with connect_via(lambda: comm):
        identity = hw.read_programmer_identity()
    assert identity.fw_board_identity is None

    # Companion case: all-non-printable does NOT collapse to None.
    fake_serial.feed(_ok_frame_bytes())
    fake_serial.feed(MSG_END_DONE.to_bytes(1, "big"))
    comm2 = make_comm()
    comm2.firmware_identity = "\x01\x02\x03"  # non-printable, but not empty

    hw2 = HardwareManager(hw_config)
    with connect_via(lambda: comm2):
        identity2 = hw2.read_programmer_identity()
    assert identity2.fw_board_identity is not None
    assert identity2.fw_board_identity != ""


def test_read_vpp_voltage_finish_on_ok(hw_config, make_comm, fake_serial) -> None:
    """read_vpp_voltage returns True when the firmware emits the trailing OK
    (finish-of-stream signal) right after the ready handshake."""
    # Two OK frames: first is the "ready" handshake; second is the loop-end signal.
    fake_serial.feed(_ok_frame_bytes())
    fake_serial.feed(b"OK: finished\n")
    hw = HardwareManager(hw_config)
    with connect_via(make_comm):
        ok = hw.read_vpp_voltage()
    assert ok is True


def test_read_vpe_voltage_finish_on_ok(hw_config, make_comm, fake_serial) -> None:
    """read_vpe_voltage mirrors read_vpp_voltage — same code path, but it
    connects with the COMMAND_READ_VPE state."""
    fake_serial.feed(_ok_frame_bytes())
    fake_serial.feed(b"OK: finished\n")
    hw = HardwareManager(hw_config)
    with connect_via(make_comm) as captured:
        ok = hw.read_vpe_voltage()
    assert ok is True
    assert captured[0]["state"] == COMMAND_READ_VPE


def test_read_vpp_voltage_error_response_returns_false(
    hw_config, make_comm, fake_serial
) -> None:
    """An ERROR response after the ready handshake returns False (not raises)."""
    fake_serial.feed(_ok_frame_bytes())  # ready handshake
    fake_serial.feed(_error_frame_bytes())  # immediate ERROR in the read loop
    hw = HardwareManager(hw_config)
    with connect_via(make_comm):
        ok = hw.read_vpp_voltage()
    assert ok is False


def test_read_vpp_voltage_ready_not_ok_returns_false(
    hw_config, make_comm, fake_serial
) -> None:
    """When the firmware's ready handshake returns ERROR, the read loop never
    starts and the call returns False."""
    fake_serial.feed(_error_frame_bytes())  # ready handshake fails
    hw = HardwareManager(hw_config)
    with connect_via(make_comm):
        ok = hw.read_vpp_voltage()
    assert ok is False


def _mv_frame(msg_id: int, rail_mv: int, vcc_mv: int = 5000) -> bytes:
    return build_frame(msg_id, struct.pack(">HH", rail_mv, vcc_mv))


def _decoded(make_comm, fake_serial, frame: bytes):
    fake_serial.feed(frame)
    return make_comm().get_response()


def test_parse_voltage_frame_returns_exact_mv(
    hw_config, make_comm, fake_serial
) -> None:
    """The firmware sends millivolts, so the host keeps every mV: 12449 is
    not rounded to the 100 mV grid the old volts-and-tenths frame forced."""
    hw = HardwareManager(hw_config)

    vpp = _decoded(make_comm, fake_serial, _mv_frame(MSG_DATA_VPP_MV, 12449, 5012))
    vpe = _decoded(make_comm, fake_serial, _mv_frame(MSG_DATA_VPE_MV, 21000, 4999))
    assert hw._parse_voltage_frame(vpp) == (12449, 5012)
    assert hw._parse_voltage_frame(vpe) == (21000, 4999)
    assert hw._parse_voltage_frame(Response(type="DATA", message="12449 mV")) is None


def test_parse_voltage_frame_does_not_depend_on_the_rendered_text(
    hw_config, make_comm, fake_serial, monkeypatch
) -> None:
    """A changed catalog wording changes the text, never the reading."""
    import dataclasses

    from firestarter.messages import CATALOG

    monkeypatch.setitem(
        CATALOG,
        MSG_DATA_VPP_MV,
        dataclasses.replace(CATALOG[MSG_DATA_VPP_MV], format="rail=%u vcc=%u"),
    )
    response = _decoded(make_comm, fake_serial, _mv_frame(MSG_DATA_VPP_MV, 12449, 5012))
    assert response.message == "rail=12449 vcc=5012"
    assert HardwareManager(hw_config)._parse_voltage_frame(response) == (12449, 5012)


def test_sample_vpp_mv_returns_median(hw_config, make_comm, fake_serial) -> None:
    """`sample_vpp_mv()` feeds three MSG_DATA_VPP_MV frames and returns the
    median mV value."""
    fake_serial.feed(_ok_frame_bytes())  # ready handshake
    for _ in range(3):
        fake_serial.feed(_mv_frame(MSG_DATA_VPP_MV, 20900))
    hw = HardwareManager(hw_config)
    with connect_via(make_comm):
        assert hw.sample_vpp_mv() == 20900


def test_sample_vpe_mv_uses_state_12(hw_config, make_comm, fake_serial) -> None:
    """`sample_vpe_mv()` mirrors `sample_vpp_mv()` but parses MSG_DATA_VPE_MV
    frames and connects with `state == COMMAND_READ_VPE` (12)."""
    fake_serial.feed(_ok_frame_bytes())  # ready handshake
    for _ in range(3):
        fake_serial.feed(_mv_frame(MSG_DATA_VPE_MV, 21000))
    hw = HardwareManager(hw_config)
    with connect_via(make_comm) as captured:
        assert hw.sample_vpe_mv() == 21000

    assert captured[0]["state"] == COMMAND_READ_VPE


def test_sample_none_returns_none_on_error(hw_config, make_comm, fake_serial) -> None:
    """Transport failure and an in-band ERROR frame both return exactly
    `None` -- never a fabricated `0` (T-111-INPUT honest-fallback)."""
    from firestarter.exceptions import ProgrammerNotFoundError

    hw = HardwareManager(hw_config)
    with connect_via(_refuse(ProgrammerNotFoundError("no port"))):
        result = hw.sample_vpp_mv()
    assert result is None

    fake_serial.feed(_ok_frame_bytes())  # ready handshake
    fake_serial.feed(_error_frame_bytes())  # error instead of a DATA frame

    hw2 = HardwareManager(hw_config)
    with connect_via(make_comm):
        result2 = hw2.sample_vpp_mv()
    assert result2 is None


def test_sample_median_of_even_n_off_grid(hw_config, make_comm, fake_serial) -> None:
    """Median of an even-N sample set (20900, 21000) is 20950, cast to
    `int` -- pins the even-N off-grid rounding behavior (Pitfall 5)."""
    fake_serial.feed(_ok_frame_bytes())  # ready handshake
    fake_serial.feed(_mv_frame(MSG_DATA_VPP_MV, 20900))
    fake_serial.feed(_mv_frame(MSG_DATA_VPP_MV, 21000))
    hw = HardwareManager(hw_config)
    with connect_via(make_comm):
        result = hw.sample_vpp_mv(n=2)

    assert isinstance(result, int)
    assert result == 20950


# dev-test-vpp-vpe-timeout fix (2026-07-03) -- `_sample_one_voltage` now
# sends an explicit DONE after its n-sample loop and BEFORE disconnecting,
# so the firmware's hw_read_voltage handler (which now recognizes OP_MSG_DONE,
# mirroring eprom_write) ends the command immediately instead of relying on
# its 1s watchdog. This replaces the superseded drain/retry host-side
# mitigation (reverted commits f7ab92a, 2352b5f) with the real firmware fix.


def test_sample_vpp_mv_sends_done_before_disconnect(
    hw_config, make_comm, fake_serial
) -> None:
    """After the n-sample loop, `_sample_one_voltage` calls `send_done()`
    on the still-open connection before `disconnect()` -- proving the
    firmware is told to end the command instead of being left dangling."""
    fake_serial.feed(_ok_frame_bytes())  # ready handshake
    for _ in range(3):
        fake_serial.feed(_mv_frame(MSG_DATA_VPP_MV, 20900))
    comm = make_comm()

    manager = Mock()
    manager.attach_mock(Mock(wraps=comm.send_done), "send_done")
    manager.attach_mock(Mock(wraps=comm.disconnect), "disconnect")
    comm.send_done = manager.send_done
    comm.disconnect = manager.disconnect

    hw = HardwareManager(hw_config)
    with connect_via(lambda: comm):
        result = hw.sample_vpp_mv()

    # A clean n-sample read still returns the median.
    assert result == 20900
    manager.send_done.assert_called_once()
    manager.disconnect.assert_called_once()
    assert [c[0] for c in manager.mock_calls] == ["send_done", "disconnect"]


@pytest.mark.parametrize(
    ("identity", "vcc_mv", "warnings"),
    [
        ("3.3.0:uno", 5600, 1),  # implausible: warned once, not per sample
        ("3.3.0:uno", 4999, 0),  # in the band
    ],
)
def test_the_host_warns_about_an_implausible_vcc_once(
    hw_config, make_comm, fake_serial, caplog, identity, vcc_mv, warnings
) -> None:
    """The firmware sends VCC in mV and no longer checks it; the host warns
    once per command with MSG_WARN_VCC_IMPLAUSIBLE's text."""
    from firestarter.messages import CATALOG, MSG_WARN_VCC_IMPLAUSIBLE

    fake_serial.feed(_ok_frame_bytes())  # ready handshake
    for _ in range(3):
        fake_serial.feed(_mv_frame(MSG_DATA_VPP_MV, 13000, vcc_mv))
    comm = make_comm()
    comm.firmware_identity = identity

    hw = HardwareManager(hw_config)
    with connect_via(lambda: comm):
        assert hw.sample_vpp_mv() == 13000

    text = CATALOG[MSG_WARN_VCC_IMPLAUSIBLE].format % vcc_mv
    assert [r.getMessage() for r in caplog.records].count(text) == warnings


@pytest.mark.parametrize(
    ("vcc_mv", "warnings"),
    [
        (5263, 1),  # default VCC jumper is 5 V: the check stays on
        (4999, 0),  # in the band
    ],
)
def test_micropetal_vcc_warning_does_not_point_at_calibration(
    hw_config, make_comm, fake_serial, caplog, vcc_mv, warnings
) -> None:
    """MicroPetal reads VCC against a fixed VREFINT and has no calibration.
    Its warning says what to check and does not name the bandgap or cal."""
    fake_serial.feed(_ok_frame_bytes())
    for _ in range(3):
        fake_serial.feed(_mv_frame(MSG_DATA_VPP_MV, 13000, vcc_mv))
    comm = make_comm()
    comm.firmware_identity = "3.3.1:micropetal"

    with connect_via(lambda: comm):
        assert HardwareManager(hw_config).sample_vpp_mv() == 13000

    texts = [r.getMessage() for r in caplog.records if "Internal VCC" in r.getMessage()]
    assert len(texts) == warnings
    for text in texts:
        assert f"{vcc_mv} mV" in text
        assert "fixed internal reference (1200 mV)" in text
        assert "VCC jumper" in text
        assert "cal" not in text.replace("calibration", "")
        assert "bandgap" not in text.lower()
        assert "not trustworthy" not in text


def test_read_adc_raw_parses_three_frames(hw_config, make_comm, fake_serial) -> None:
    """`read_adc_raw()` decodes the three MSG_DATA_ADC_RAW (0xE7) frames the
    firmware emits in one sweep, as full integers.

    This is the whole reason the message exists: MSG_DATA_VPP_VOLTAGE carries
    only tenths of a volt, so no calibration measurement can be taken through
    it. Every field here must survive the round trip exactly.
    """
    # No ready handshake frame: find_and_connect is patched out below, and in
    # production it is what consumes the firmware's MSG_OK_READY. The first
    # thing this method sees on the wire is DATA frame 1.
    # mode, divider_adc, bandgap_adc, voltage_mv, vcc_mv, r1, r2
    rows = [
        (0, 0, 205, 0, 5495, 270000, 44000),
        (1, 344, 205, 13173, 5495, 270000, 44000),
        (2, 400, 205, 15313, 5495, 270000, 44000),
    ]
    for row in rows:
        fake_serial.feed(build_frame(0xE7, struct.pack(">BHHHHII", *row)))
    hw = HardwareManager(hw_config)
    with connect_via(make_comm):
        frames = hw.read_adc_raw()

    assert frames is not None
    assert len(frames) == 3
    assert frames[0] == {
        "mode": 0,
        "divider_adc": 0,
        "bandgap_adc": 205,
        "voltage_mv": 0,
        "vcc_mv": 5495,
        "r1": 270000,
        "r2": 44000,
    }
    assert frames[1]["voltage_mv"] == 13173
    assert frames[2]["mode"] == 2
    # All three carry the same bandgap count: one sweep, one pot setting.
    assert {f["bandgap_adc"] for f in frames} == {205}


def test_read_adc_raw_returns_none_when_nothing_parses(
    hw_config, make_comm, fake_serial
) -> None:
    """Non-vacuity: when none of the three DATA frames is an ADC frame the
    method returns None, an honest 'not measured', never a fabricated
    zero-filled reading."""
    # Three DATA frames that read cleanly but are not ADC frames: each is
    # skipped by the parser, none is a transport error.
    for _ in range(3):
        fake_serial.feed(_mv_frame(MSG_DATA_VPP_MV, 20900))
    hw = HardwareManager(hw_config)
    with connect_via(make_comm):
        assert hw.read_adc_raw() is None
    # All three frames were consumed, so the None is the parse result, not
    # a timeout on an empty wire.
    assert fake_serial.read(1) == b""


def test_read_adc_raw_records_an_unknown_command(
    hw_config, make_comm, fake_serial
) -> None:
    """An image without CMD_DEV_ADC answers MSG_ERR_UNKNOWN_CMD. The method
    still returns None, and records the id so the CLI can name the cause."""
    fake_serial.feed(build_frame(MSG_ERR_UNKNOWN_CMD, bytes([17])))

    hw = HardwareManager(hw_config)
    hw.last_adc_error_code = 0x01  # a previous call's id must not survive
    with connect_via(make_comm):
        assert hw.read_adc_raw() is None
    assert hw.last_adc_error_code == MSG_ERR_UNKNOWN_CMD


def test_read_adc_raw_clears_the_error_on_success(
    hw_config, make_comm, fake_serial
) -> None:
    for mode in range(3):
        fake_serial.feed(
            build_frame(
                0xE7, struct.pack(">BHHHHII", mode, 0, 205, 0, 5495, 270000, 44000)
            )
        )

    hw = HardwareManager(hw_config)
    hw.last_adc_error_code = MSG_ERR_UNKNOWN_CMD
    with connect_via(make_comm):
        assert hw.read_adc_raw() is not None
    assert hw.last_adc_error_code is None


def _cfg_ack(params: bytes) -> bytes:
    from firestarter.messages import MSG_OK_CFG

    return build_frame(MSG_OK_CFG, params)


def _read_calibration(hw_config, make_comm, fake_serial, params: bytes):
    fake_serial.feed(_cfg_ack(params))
    hw = HardwareManager(hw_config)
    with connect_via(make_comm):
        return hw.read_calibration()


def test_read_calibration_reads_bandgap_and_count_from_current_ack(
    hw_config, make_comm, fake_serial
) -> None:
    params = struct.pack(">IIBHH", 270000, 44000, 0xFF, 1083, 206)
    cal = _read_calibration(hw_config, make_comm, fake_serial, params)
    assert cal == {"r1": 270000, "r2": 44000, "bandgap_mv": 1083, "bandgap_adc": 206}


def test_read_calibration_reads_a_zero_count_from_a_board_without_calibration(
    hw_config, make_comm, fake_serial
) -> None:
    params = struct.pack(">IIBHH", 270000, 44000, 0xFF, 1100, 0)
    cal = _read_calibration(hw_config, make_comm, fake_serial, params)
    assert cal is not None and cal["bandgap_adc"] == 0


def test_read_hardware_config_returns_the_override(
    hw_config, make_comm, fake_serial
) -> None:
    params = struct.pack(">IIBHH", 270000, 44000, 4, 1083, 206)
    fake_serial.feed(_cfg_ack(params))
    with connect_via(make_comm):
        stored = HardwareManager(hw_config).read_hardware_config()
    assert stored == {
        "r1": 270000,
        "r2": 44000,
        "override": 4,
        "bandgap_mv": 1083,
        "bandgap_adc": 206,
    }


def test_read_calibration_returns_none_for_another_ack(
    hw_config, make_comm, fake_serial
) -> None:
    """An OK that is not MSG_OK_CFG carries no calibration."""
    from firestarter.messages import MSG_OK_READY

    fake_serial.feed(build_frame(MSG_OK_READY, struct.pack(">H", 512)))
    with connect_via(make_comm):
        assert HardwareManager(hw_config).read_calibration() is None


@pytest.mark.parametrize("rail", ["vpp", "vpe"])
def test_voltage_monitor_timeout_sends_done_before_close(
    hw_config, make_comm, fake_serial, rail
) -> None:
    """A bounded monitor must stop the active rail, not await a watchdog."""
    fake_serial.feed(_ok_frame_bytes())
    fake_serial.feed(
        _mv_frame(MSG_DATA_VPP_MV if rail == "vpp" else MSG_DATA_VPE_MV, 12000)
    )
    comm = make_comm()
    manager = Mock()
    manager.attach_mock(Mock(wraps=comm.send_done), "done")
    manager.attach_mock(Mock(wraps=comm.disconnect), "close")
    comm.send_done, comm.disconnect = manager.done, manager.close
    hw = HardwareManager(hw_config)
    with connect_via(lambda: comm):
        assert getattr(hw, f"read_{rail}_voltage")(timeout_seconds=-1)
    assert [call[0] for call in manager.mock_calls] == ["done", "close"]


@pytest.mark.parametrize("rail", ["vpp", "vpe"])
@pytest.mark.parametrize("failure", [None, "serial", "timeout", "interrupt"])
def test_voltage_monitor_interrupt_finishes_or_reports_transport_failure(
    hw_config, make_comm, fake_serial, monkeypatch, rail, failure, caplog
) -> None:
    from firestarter.exceptions import SerialError, SerialTimeoutError

    fake_serial.feed(_ok_frame_bytes())
    comm = make_comm()
    # Finish the real ready handshake, then interrupt while awaiting a sample.
    get_response = comm.get_response
    calls = 0

    def interrupted_response(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return get_response(*args, **kwargs)
        raise KeyboardInterrupt

    monkeypatch.setattr(comm, "get_response", interrupted_response)
    error = {
        "serial": SerialError,
        "timeout": SerialTimeoutError,
        "interrupt": KeyboardInterrupt,
    }.get(failure)
    done = Mock(wraps=comm.send_done)
    if error:
        done.side_effect = error("USB lost during DONE")
    manager = Mock()
    manager.attach_mock(done, "done")
    manager.attach_mock(Mock(wraps=comm.disconnect), "close")
    comm.send_done, comm.disconnect = manager.done, manager.close
    with connect_via(lambda: comm):
        result = getattr(HardwareManager(hw_config), f"read_{rail}_voltage")()
    assert result is (failure is None)
    assert calls == 2
    assert [call[0] for call in manager.mock_calls] == ["done", "close"]
    if failure:
        assert f"Failed to stop {rail.upper()} reading" in caplog.text
    if failure == "interrupt":
        assert "interrupted while sending DONE" in caplog.text


@pytest.mark.parametrize("rail", ["vpp", "vpe"])
def test_voltage_monitor_interrupt_before_ready_sends_done(
    hw_config, make_comm, fake_serial, monkeypatch, rail
) -> None:
    """The firmware turns on the rail before READY and accepts DONE before
    the start ACK, so a Ctrl+C during expect_ack() also sends DONE."""
    comm = make_comm()
    monkeypatch.setattr(comm, "expect_ack", Mock(side_effect=KeyboardInterrupt))
    comm.send_done = Mock()
    with connect_via(lambda: comm):
        assert getattr(HardwareManager(hw_config), f"read_{rail}_voltage")()
    comm.send_done.assert_called_once()


@pytest.mark.parametrize("rail", ["vpp", "vpe"])
def test_voltage_monitor_ready_error_does_not_send_done(
    hw_config, make_comm, fake_serial, rail
) -> None:
    """An ERROR as the ready ack ends the command: no DONE."""
    fake_serial.feed(_error_frame_bytes())
    comm = make_comm()
    comm.send_done = Mock()
    with connect_via(lambda: comm):
        assert not getattr(HardwareManager(hw_config), f"read_{rail}_voltage")()
    comm.send_done.assert_not_called()


@pytest.mark.parametrize("rail", ["vpp", "vpe"])
def test_voltage_monitor_ready_not_implemented_does_not_send_done(
    hw_config, make_comm, fake_serial, monkeypatch, rail
) -> None:
    from firestarter.exceptions import ProtocolNotImplementedError

    comm = make_comm()
    monkeypatch.setattr(
        comm, "expect_ack", Mock(side_effect=ProtocolNotImplementedError("no"))
    )
    comm.send_done = Mock()
    with connect_via(lambda: comm):
        with pytest.raises(ProtocolNotImplementedError):
            getattr(HardwareManager(hw_config), f"read_{rail}_voltage")()
    comm.send_done.assert_not_called()


@pytest.mark.parametrize("rail", ["vpp", "vpe"])
def test_voltage_monitor_finished_by_firmware_does_not_send_done(
    hw_config, make_comm, fake_serial, rail
) -> None:
    fake_serial.feed(_ok_frame_bytes())
    fake_serial.feed(_ok_frame_bytes())
    comm = make_comm()
    comm.send_done = Mock()
    with connect_via(lambda: comm):
        assert getattr(HardwareManager(hw_config), f"read_{rail}_voltage")()
    comm.send_done.assert_not_called()


@pytest.mark.parametrize("rail", ["vpp", "vpe"])
def test_voltage_monitor_interrupt_during_disconnect_gives_no_traceback(
    hw_config, make_comm, fake_serial, monkeypatch, rail
) -> None:
    """A second Ctrl+C during the cleanup must not leave the function."""
    comm = make_comm()
    monkeypatch.setattr(comm, "expect_ack", Mock(side_effect=KeyboardInterrupt))
    comm.send_done = Mock()
    comm.disconnect = Mock(side_effect=KeyboardInterrupt)
    with connect_via(lambda: comm):
        assert getattr(HardwareManager(hw_config), f"read_{rail}_voltage")()
    comm.send_done.assert_called_once()
    comm.disconnect.assert_called_once()


@pytest.mark.parametrize("rail", ["vpp", "vpe"])
def test_voltage_monitor_transport_error_logs_one_error(
    hw_config, make_comm, fake_serial, rail, caplog
) -> None:
    """After a transport error, a DONE failure in cleanup is debug only."""
    from firestarter.exceptions import SerialError

    fake_serial.feed(_ok_frame_bytes())
    comm = make_comm()
    original_get_response = comm.get_response
    responses = iter((original_get_response,))

    def get_response(*args, **kwargs):
        for first in responses:
            return first(*args, **kwargs)
        raise SerialError("USB lost")

    comm.get_response = Mock(side_effect=get_response)
    comm.send_done = Mock(side_effect=SerialError("USB lost"))
    with caplog.at_level(logging.DEBUG):
        with connect_via(lambda: comm):
            assert not getattr(HardwareManager(hw_config), f"read_{rail}_voltage")()
    comm.send_done.assert_called_once()
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert [r.getMessage() for r in errors] == [
        f"Failed to read {rail.upper()} voltage: USB lost"
    ]
    assert f"Failed to stop {rail.upper()} reading" in caplog.text


@pytest.mark.parametrize("rail", ["vpp", "vpe"])
def test_voltage_monitor_unexpected_response_stops_firmware(
    hw_config, make_comm, fake_serial, rail
) -> None:
    fake_serial.feed(_ok_frame_bytes())
    comm = make_comm()
    comm.send_done = Mock(wraps=comm.send_done)
    original_get_response = comm.get_response
    responses = iter(
        (original_get_response(), Response(type="TIMEOUT", message="no frame"))
    )
    comm.get_response = Mock(side_effect=lambda *args, **kwargs: next(responses))
    with connect_via(lambda: comm):
        assert not getattr(HardwareManager(hw_config), f"read_{rail}_voltage")()
    comm.send_done.assert_called_once()


@pytest.mark.parametrize("rail", ["vpp", "vpe"])
@pytest.mark.parametrize("failure", ["parse", "transport"])
def test_voltage_monitor_loop_exception_stops_firmware(
    hw_config, make_comm, fake_serial, monkeypatch, rail, failure
) -> None:
    """henols/firestarter#181: an exception inside the started monitor loop
    (a HardwareOperationError while a DATA frame is parsed, or a transport
    error) still sends DONE once, before the port closes, so the firmware
    turns its rail off without waiting for the watchdog."""
    from firestarter.exceptions import HardwareOperationError, SerialTimeoutError

    fake_serial.feed(_ok_frame_bytes())
    fake_serial.feed(
        _mv_frame(MSG_DATA_VPP_MV if rail == "vpp" else MSG_DATA_VPE_MV, 12000)
    )
    comm = make_comm()
    events = []
    comm.send_done = Mock(side_effect=lambda: events.append("done"))
    original_disconnect = comm.disconnect
    monkeypatch.setattr(
        comm, "disconnect", lambda: (events.append("disconnect"), original_disconnect())
    )
    manager = HardwareManager(hw_config)
    if failure == "parse":
        monkeypatch.setattr(
            manager,
            "_parse_voltage_frame",
            Mock(side_effect=HardwareOperationError("bad voltage frame")),
        )
    else:
        original_get_response = comm.get_response
        responses = iter((original_get_response,))

        def get_response(*args, **kwargs):
            # One frame is read normally, then the link times out.
            for first in responses:
                return first(*args, **kwargs)
            raise SerialTimeoutError("link lost")

        comm.get_response = Mock(side_effect=get_response)
    with connect_via(lambda: comm):
        assert not getattr(manager, f"read_{rail}_voltage")()
    comm.send_done.assert_called_once()
    assert events[-2:] == ["done", "disconnect"]


@pytest.mark.parametrize("rail", ["vpp", "vpe"])
def test_voltage_monitor_timed_done_error_is_stop_failure(
    hw_config, make_comm, fake_serial, rail, caplog
) -> None:
    from firestarter.exceptions import SerialTimeoutError

    fake_serial.feed(_ok_frame_bytes())
    fake_serial.feed(
        _mv_frame(MSG_DATA_VPP_MV if rail == "vpp" else MSG_DATA_VPE_MV, 12000)
    )
    comm = make_comm()
    comm.send_done = Mock(side_effect=SerialTimeoutError("DONE timed out"))
    with connect_via(lambda: comm):
        assert not getattr(HardwareManager(hw_config), f"read_{rail}_voltage")(
            timeout_seconds=-1
        )
    comm.send_done.assert_called_once()
    assert f"Failed to stop {rail.upper()} reading" in caplog.text
    assert f"Failed to read {rail.upper()} voltage" not in caplog.text
