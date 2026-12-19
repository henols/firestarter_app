"""The settle delay and the drain window depend on whether opening the port
resets the board (serial_comm.is_native_usb_port)."""

from types import SimpleNamespace

import pytest

from firestarter import serial_comm, usb_boards

from .conftest import _FakeSerial


def _port(device, **ids):
    return SimpleNamespace(device=device, manufacturer=None, vid=None, pid=None, **ids)


def _bus(monkeypatch, *ports):
    monkeypatch.setattr(usb_boards, "_comports", lambda: list(ports))


@pytest.fixture
def sleeps(monkeypatch):
    calls: list[float] = []
    monkeypatch.setattr(serial_comm.time, "sleep", lambda s: calls.append(s))
    monkeypatch.setattr(serial_comm.serial, "Serial", lambda *a, **kw: _FakeSerial())
    return calls


def _firestarter(device):
    p = _port(device)
    p.manufacturer = "Firestarter"
    return p


def _leonardo(device):
    p = _port(device)
    p.vid, p.pid = 0x2341, 0x8036
    return p


def _uno(device):
    p = _port(device)
    p.vid, p.pid = 0x2341, 0x0043
    return p


def _ch340(device):
    p = _port(device)
    p.vid, p.pid = 0x1A86, 0x7523
    return p


@pytest.mark.parametrize(
    "make, native",
    [(_firestarter, True), (_leonardo, True), (_uno, False), (_ch340, False)],
)
def test_is_native_usb_port_by_identity(monkeypatch, make, native):
    _bus(monkeypatch, make("/dev/ttyACM0"))
    assert serial_comm.is_native_usb_port("/dev/ttyACM0") is native


def test_unlisted_port_is_not_native(monkeypatch):
    _bus(monkeypatch)
    assert serial_comm.is_native_usb_port("/dev/ttyACM0") is False


def test_symlink_is_resolved(monkeypatch, tmp_path):
    target = tmp_path / "ttyACM7"
    target.touch()
    link = tmp_path / "usb-Firestarter-if00"
    link.symlink_to(target)
    _bus(monkeypatch, _firestarter(str(target)))
    assert serial_comm.is_native_usb_port(str(link)) is True


def test_identity_error_is_not_native(monkeypatch):
    def boom():
        raise OSError("no sysfs")

    monkeypatch.setattr(usb_boards, "_comports", boom)
    assert serial_comm.is_native_usb_port("/dev/ttyACM0") is False


def test_native_port_skips_settle_and_shortens_drain(monkeypatch, sleeps):
    waits: list[float] = []
    monkeypatch.setattr(
        serial_comm.SerialCommunicator,
        "_wait_for_boot_ready",
        lambda self, t: waits.append(t) or False,
    )
    _bus(monkeypatch, _firestarter("/dev/ttyACM0"))
    comm = serial_comm.SerialCommunicator("/dev/ttyACM0")
    assert waits == []
    assert serial_comm.CONNECTION_STABILIZE_DELAY not in sleeps
    assert comm.drain_window_s == serial_comm.NATIVE_USB_DRAIN_WINDOW_S


@pytest.mark.parametrize("make", [_uno, _ch340])
def test_resetting_port_waits_for_boot_ready(monkeypatch, sleeps, make):
    waits: list[float] = []
    monkeypatch.setattr(
        serial_comm.SerialCommunicator,
        "_wait_for_boot_ready",
        lambda self, t: waits.append(t) or False,
    )
    _bus(monkeypatch, make("/dev/ttyUSB0"))
    comm = serial_comm.SerialCommunicator("/dev/ttyUSB0")
    assert waits == [serial_comm.CONNECTION_STABILIZE_DELAY]
    assert comm.drain_window_s == serial_comm.INPUT_DRAIN_WINDOW_S


def test_unknown_port_waits_for_boot_ready(monkeypatch, sleeps):
    waits: list[float] = []
    monkeypatch.setattr(
        serial_comm.SerialCommunicator,
        "_wait_for_boot_ready",
        lambda self, t: waits.append(t) or False,
    )
    _bus(monkeypatch)
    comm = serial_comm.SerialCommunicator("/dev/ttyS0")
    assert waits == [serial_comm.CONNECTION_STABILIZE_DELAY]
    assert comm.drain_window_s == serial_comm.INPUT_DRAIN_WINDOW_S


def test_class_default_drain_window():
    # Instances built without __init__ (conftest make_comm) use the long window.
    comm = serial_comm.SerialCommunicator.__new__(serial_comm.SerialCommunicator)
    assert comm.drain_window_s == serial_comm.INPUT_DRAIN_WINDOW_S
