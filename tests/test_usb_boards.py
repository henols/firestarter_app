"""The boards on the USB bus, read from their USB identity (usb_boards)."""

from types import SimpleNamespace

import pytest

from firestarter import usb_boards
from firestarter.serial_comm import SerialCommunicator


def _port(
    device, vid=None, pid=None, manufacturer=None, description=None, product=None
):
    return SimpleNamespace(
        device=device,
        vid=vid,
        pid=pid,
        manufacturer=manufacturer,
        description=description,
        product=product,
    )


MICROPETAL = _port(
    "/dev/ttyACM0",
    0x1209,
    0x0001,
    "Firestarter",
    "Firestarter PY32F071",
    "Firestarter PY32F071",
)
UNO = _port("/dev/ttyACM1", 0x2341, 0x0043, "Arduino (www.arduino.cc)")
LEONARDO = _port("/dev/ttyACM2", 0x2341, 0x8036, "Arduino LLC")
CH340 = _port("/dev/ttyUSB0", 0x1A86, 0x7523, None, "USB2.0-Serial")
MOUSE_SERIAL = _port("/dev/ttyS0", None, None, None, "n/a")
GENERIC = _port("/dev/ttyACM9", 0x1234, 0x5678, "Acme", "USB Serial Device")


class TestClassify:
    @pytest.mark.parametrize(
        ("port", "kind"),
        [
            (MICROPETAL, usb_boards.KIND_FIRESTARTER),
            (UNO, usb_boards.KIND_UNO),
            (_port("x", 0x2A03, 0x0043), usb_boards.KIND_UNO),
            (LEONARDO, usb_boards.KIND_LEONARDO),
            (_port("x", 0x2341, 0x0036), usb_boards.KIND_LEONARDO),
            (CH340, usb_boards.KIND_SERIAL_BRIDGE),
            (_port("x", 0x0403, 0x6001), usb_boards.KIND_SERIAL_BRIDGE),
            (_port("x", 0x10C4, 0xEA60), usb_boards.KIND_SERIAL_BRIDGE),
            (MOUSE_SERIAL, None),
            (GENERIC, None),
        ],
    )
    def test_kind(self, port, kind):
        assert usb_boards.classify(port) == kind

    def test_firestarter_manufacturer_wins_over_ids(self):
        port = _port("x", 0x2341, 0x0043, "Firestarter")
        assert usb_boards.classify(port) == usb_boards.KIND_FIRESTARTER

    def test_candidates_keep_the_old_string_matches(self):
        assert usb_boards.is_candidate(GENERIC)  # "USB Serial" description
        assert usb_boards.is_candidate(_port("x", manufacturer="FTDI"))
        assert not usb_boards.is_candidate(MOUSE_SERIAL)


class TestListTargets:
    def test_ports_sorted_and_labelled(self, monkeypatch):
        monkeypatch.setattr(
            usb_boards, "_comports", lambda: [CH340, MOUSE_SERIAL, UNO, MICROPETAL]
        )
        targets = usb_boards.list_targets()
        assert [t.port for t in targets] == [
            "/dev/ttyACM0",
            "/dev/ttyACM1",
            "/dev/ttyUSB0",
        ]
        assert targets[0].describe() == (
            "/dev/ttyACM0  Firestarter PY32F071 (Firestarter firmware)"
        )
        assert targets[1].label == "Arduino Uno"
        assert targets[2].label == "USB serial board (CH340)"

    def test_loader_is_listed_only_when_asked(self, monkeypatch):
        monkeypatch.setattr(usb_boards, "_loader_count", lambda: 1)
        assert usb_boards.list_targets() == []
        (loader,) = usb_boards.list_targets(include_loader=True)
        assert loader.is_loader and loader.port is None
        assert "bootloader" in loader.describe()

    def test_serial_and_firmware_from_the_usb_identity(self, monkeypatch):
        board = SimpleNamespace(
            **vars(MICROPETAL),
            serial_number="4150345035393519003E6447",
            interface="3.3.2b7.dev12:micropetal",
        )
        uno = SimpleNamespace(
            **vars(UNO), serial_number="5573630373935", interface=None
        )
        monkeypatch.setattr(usb_boards, "_comports", lambda: [uno, board])
        micropetal, arduino = usb_boards.list_targets()
        assert micropetal.serial == "4150345035393519003E6447"
        assert micropetal.firmware == "3.3.2b7.dev12:micropetal"
        assert arduino.serial == "5573630373935"
        assert arduino.firmware is None

    def test_port_kind_and_presence(self, monkeypatch):
        monkeypatch.setattr(usb_boards, "_comports", lambda: [LEONARDO])
        assert usb_boards.port_kind("/dev/ttyACM2") == usb_boards.KIND_LEONARDO
        assert usb_boards.port_kind("/dev/ttyACM7") is None
        assert usb_boards.port_present("/dev/ttyACM2")
        assert not usb_boards.port_present("/dev/ttyACM7")
        assert not usb_boards.port_present(None)


def test_port_scan_finds_a_bridge_by_vid(monkeypatch):
    """A CH340 clone whose strings name no known word is still probed."""
    monkeypatch.setattr(
        "serial.tools.list_ports.comports", lambda: [CH340, MOUSE_SERIAL]
    )
    assert SerialCommunicator._list_potential_ports() == ["/dev/ttyUSB0"]


@pytest.mark.parametrize(
    "port, expected",
    [
        (LEONARDO, False),
        (_port("/dev/ttyACM3", 0x2A03, 0x8036), False),
        (_port("/dev/ttyACM3", 0x2341, 0x0036), True),
        (_port("/dev/ttyACM3", 0x2A03, 0x0036), True),
        (CH340, False),
    ],
)
def test_is_leonardo_bootloader(port, expected):
    assert usb_boards.is_leonardo_bootloader(port) is expected


class TestFirmwareIdentity:
    """Only a Firestarter board's interface string in the version:board form
    is firmware identity. Older firmware names the product there."""

    @pytest.mark.parametrize(
        ("interface", "expected"),
        [
            ("3.3.2b6:micropetal", "3.3.2b6:micropetal"),
            ("3.3.2b7.dev12:micropetal", "3.3.2b7.dev12:micropetal"),
            ("3.4.0:micropetal", "3.4.0:micropetal"),
            ("Firestarter PY32F071", None),
            ("3.3.2b6", None),
            ("", None),
            (None, None),
        ],
    )
    def test_firestarter_interface(self, interface, expected):
        port = SimpleNamespace(**vars(MICROPETAL), interface=interface)
        assert usb_boards.firmware_identity(port) == expected

    def test_other_boards_have_none(self):
        port = SimpleNamespace(**vars(UNO), interface="3.3.2b6:micropetal")
        assert usb_boards.firmware_identity(port) is None

    def test_missing_attributes(self):
        assert usb_boards.firmware_identity(MICROPETAL) is None
        assert usb_boards.serial_number(MICROPETAL) is None
