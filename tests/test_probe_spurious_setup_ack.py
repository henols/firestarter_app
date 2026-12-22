"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Probe recovery past a spurious `MSG_ERR_EMPTY_INPUT` frame on Uno-class
hardware.

`MSG_ERR_EMPTY_INPUT` is a generic catch-all the firmware reuses for any
COBS/CRC/framing decode failure, not only a genuinely empty read
(`firestarter.cpp`'s CMD_IDLE decoder and `rurp_serial_utils.cpp`'s
`_drain_to_delimiter`). Uno-class boards have two other instances of the same
hazard class (`serial_comm.py`'s `PREFIX_REGEX` rightmost-match comment for
PD1/TX garbage, and firmware's `rurp_set_communication_mode()` for PD0/RX
garbage around a DTR reset) — a stray frame of this kind can arrive
interleaved with the genuine setup ack. Uno-class boards reset on every port
open, so a probe that gave up on the first such frame would fail on every
retry.

`SerialCommunicator._probe_port` reads past the generic error text for a
bounded wall-clock deadline (`SETUP_ACK_RECOVERY_TIMEOUT_S`), discarding only
responses whose text is that exact generic string. A noisy board can emit
more than one such frame after the send, so one fixed retry is not enough.

These tests replay that frame ordering through a `_FakeSerial` — no hardware
is needed to prove the host logic. The one- and two-frame tests pin that the
probe recovers past either count. The negative-control test confirms a
genuine, non-recoverable decode error still fails the probe, bounded by the
same deadline rather than hanging.
"""

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

from firestarter import serial_comm
from firestarter.messages import MSG_ERR_EMPTY_INPUT, MSG_OK_READY
from firestarter.serial_comm import SerialCommunicator

from .conftest import _FakeSerial, build_frame


@contextmanager
def _on_port(fake_ser: _FakeSerial):
    """The probe's own SerialCommunicator opens `fake_ser`; the board-reset
    drain before the send is skipped, so the queued frames stay for the ack
    read."""
    with (
        patch.object(serial_comm.serial, "Serial", return_value=fake_ser),
        patch.object(serial_comm, "CONNECTION_STABILIZE_DELAY", 0),
        patch.object(SerialCommunicator, "consume_remaining_input", return_value=None),
    ):
        yield


def test_probe_port_recovers_from_spurious_empty_input_ahead_of_real_ack() -> None:
    """A spurious `Empty input` frame ahead of the genuine "OK: Ready" must
    not sink the probe — the real ack is one read away.
    """
    fake_ser = _FakeSerial()
    fake_ser.feed(build_frame(MSG_ERR_EMPTY_INPUT, b""))
    fake_ser.feed(build_frame(MSG_OK_READY, b""))

    with _on_port(fake_ser):
        comm = SerialCommunicator._probe_port(
            port_name="/dev/fake",
            baud_rate=250000,
            command_to_send={"state": 13},
            config_manager=MagicMock(),
            allow_outdated_firmware=True,
        )

    assert comm is not None
    assert comm.programmer_info == "Ready"


def test_probe_port_recovers_from_two_spurious_empty_input_frames_ahead_of_real_ack() -> (
    None
):
    """Two `Empty input` frames before the real ack. A single bounded retry
    survives one; the probe must also survive two, which a wall-clock
    deadline (rather than a fixed retry count) gives.
    """
    fake_ser = _FakeSerial()
    fake_ser.feed(build_frame(MSG_ERR_EMPTY_INPUT, b""))
    fake_ser.feed(build_frame(MSG_ERR_EMPTY_INPUT, b""))
    fake_ser.feed(build_frame(MSG_OK_READY, b""))

    with _on_port(fake_ser):
        comm = SerialCommunicator._probe_port(
            port_name="/dev/fake",
            baud_rate=250000,
            command_to_send={"state": 13},
            config_manager=MagicMock(),
            allow_outdated_firmware=True,
        )

    assert comm is not None
    assert comm.programmer_info == "Ready"


def test_probe_port_still_fails_on_a_genuine_unrecoverable_error() -> None:
    """Negative control: a real rejection with nothing recoverable behind it
    must still fail the probe — the recovery must not paper over genuine
    errors.
    """
    fake_ser = _FakeSerial()
    fake_ser.feed(build_frame(MSG_ERR_EMPTY_INPUT, b""))

    with (
        _on_port(fake_ser),
        # The window is spent on an empty wire either way; its length is
        # not what this test checks.
        patch("firestarter.serial_comm.SETUP_ACK_RECOVERY_TIMEOUT_S", 0.1),
    ):
        comm = SerialCommunicator._probe_port(
            port_name="/dev/fake",
            baud_rate=250000,
            command_to_send={"state": 13},
            config_manager=MagicMock(),
            allow_outdated_firmware=True,
        )

    assert comm is None
    assert not fake_ser.is_open
