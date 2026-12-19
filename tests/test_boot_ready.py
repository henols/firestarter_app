"""The wait for MSG_DATA_BOOT_READY after opening a port that resets the board
(SerialCommunicator._wait_for_boot_ready)."""

import time

import pytest
import serial

from firestarter import serial_comm, usb_boards
from firestarter.messages import CATALOG, MSG_DATA_BOOT_READY, SEVERITY_INFO

from .conftest import _FakeSerial, build_frame

READY = build_frame(MSG_DATA_BOOT_READY, b"")
# Any other known frame that has no parameters.
OTHER_ID = next(
    m.id for m in CATALOG.values() if m.severity == SEVERITY_INFO and m.params == ()
)
OTHER = build_frame(OTHER_ID, b"")


@pytest.fixture
def port(monkeypatch):
    """The fake port that the next SerialCommunicator opens. The port has no
    USB identity, so it counts as a port that resets the board."""
    fake = _FakeSerial()
    monkeypatch.setattr(serial_comm.serial, "Serial", lambda *a, **kw: fake)
    monkeypatch.setattr(usb_boards, "_comports", lambda: [])
    return fake


def _connect():
    start = time.monotonic()
    comm = serial_comm.SerialCommunicator("/dev/ttyUSB0")
    return comm, time.monotonic() - start


def test_ready_frame_ends_wait_early(port):
    port.feed(READY)
    comm, elapsed = _connect()
    assert elapsed < serial_comm.CONNECTION_STABILIZE_DELAY / 2
    assert comm.drain_window_s == serial_comm.NATIVE_USB_DRAIN_WINDOW_S
    assert port.timeout == 0.1  # restored


def test_other_frames_do_not_end_wait(port):
    port.feed(b"boot noise\n" + OTHER + OTHER + READY)
    comm, elapsed = _connect()
    assert elapsed < serial_comm.CONNECTION_STABILIZE_DELAY / 2
    assert comm.drain_window_s == serial_comm.NATIVE_USB_DRAIN_WINDOW_S
    assert MSG_DATA_BOOT_READY in comm.seen_message_ids


def test_bytes_after_ready_stay_for_the_drain(port):
    port.feed(READY + OTHER)
    _connect()
    assert port.in_waiting == len(OTHER)


@pytest.mark.parametrize("rx", [b"", OTHER])
def test_no_ready_frame_waits_full_delay(monkeypatch, port, rx):
    monkeypatch.setattr(serial_comm, "CONNECTION_STABILIZE_DELAY", 0.2)
    port.feed(rx)
    comm, elapsed = _connect()
    assert elapsed >= 0.2
    assert comm.drain_window_s == serial_comm.INPUT_DRAIN_WINDOW_S
    assert port.timeout == 0.1  # restored


def test_zero_delay_reads_nothing(monkeypatch, port):
    monkeypatch.setattr(serial_comm, "CONNECTION_STABILIZE_DELAY", 0)
    port.feed(READY)
    comm, _ = _connect()
    assert port.in_waiting == len(READY)
    assert comm.drain_window_s == serial_comm.INPUT_DRAIN_WINDOW_S


def test_read_error_is_not_fatal(monkeypatch, port):
    def boom(n=1):
        raise serial.SerialException("device reports readiness to read")

    monkeypatch.setattr(port, "read", boom)
    comm, elapsed = _connect()
    assert elapsed < serial_comm.CONNECTION_STABILIZE_DELAY / 2
    assert comm.drain_window_s == serial_comm.INPUT_DRAIN_WINDOW_S
    assert port.timeout == 0.1  # restored
