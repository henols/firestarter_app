"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The boards on the USB bus, read from their USB identity. No port is opened.

`fw` uses this to find the board to install on: a programmer that runs
Firestarter firmware, an Arduino with no Firestarter firmware yet, or a
MicroPetal Uno in its PY32 ROM loader (which has no serial port). The USB
identity only suggests what a port is. The firmware identity, or the MCU
signature that avrdude reads, is the authority.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

import serial.tools.list_ports

logger = logging.getLogger("UsbBoards")

# The USB manufacturer string of the firmware's own CDC device (the MicroPetal
# Uno). Match it, not the VID:PID: older firmware uses the pid.codes test PID
# 1209:0001, and newer firmware uses 1209:FE57, which pid.codes has not
# allocated yet.
FIRMWARE_USB_MANUFACTURER = "Firestarter"

KIND_FIRESTARTER = "firestarter"
KIND_UNO = "uno"
KIND_LEONARDO = "leonardo"
KIND_SERIAL_BRIDGE = "serial-bridge"
KIND_LOADER = "py32-loader"

# Arduino Uno R3 and its relatives with a USB-serial MCU (16U2/8U2).
_UNO_IDS = frozenset(
    {(0x2341, 0x0043), (0x2341, 0x0001), (0x2341, 0x0243), (0x2A03, 0x0043)}
)
# Arduino Leonardo: the sketch (0x8036) and the Caterina bootloader (0x0036).
_LEONARDO_BOOTLOADER_IDS = frozenset({(0x2341, 0x0036), (0x2A03, 0x0036)})
_LEONARDO_IDS = (
    frozenset({(0x2341, 0x8036), (0x2A03, 0x8036)}) | _LEONARDO_BOOTLOADER_IDS
)
# USB-serial bridge chips on Uno-class clones. Such a board has a 328P or a
# 328PB. It never has a 32U4, so it never gets the 1200-baud reset.
_SERIAL_BRIDGE_VIDS = {0x1A86: "CH340", 0x0403: "FTDI", 0x10C4: "CP210x"}
# Manufacturer and description strings that an older scan matched. Kept, so a
# board the scan found before is still found.
_MANUFACTURER_WORDS = ("Arduino", "FTDI", "CH340")
_DESCRIPTION_WORDS = ("USB Serial",)

_LOADER_LABEL = "MicroPetal Uno (bootloader)"

# The firmware's USB interface string: its version and board, the same text
# that the firmware reports over serial, for example "3.3.2b6:micropetal".
# Older firmware names the product there instead, which does not match.
_FIRMWARE_INTERFACE_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+[0-9A-Za-z.+]*:[a-z0-9_]+")


def classify(port: Any) -> str | None:
    """What the USB identity of a pyserial port says it is, or None."""
    manufacturer = getattr(port, "manufacturer", None) or ""
    if FIRMWARE_USB_MANUFACTURER in manufacturer:
        return KIND_FIRESTARTER
    ids = (getattr(port, "vid", None), getattr(port, "pid", None))
    if ids in _UNO_IDS:
        return KIND_UNO
    if ids in _LEONARDO_IDS:
        return KIND_LEONARDO
    if ids[0] in _SERIAL_BRIDGE_VIDS:
        return KIND_SERIAL_BRIDGE
    return None


def is_leonardo_bootloader(port: Any) -> bool:
    """True when the USB identity of the port is the Leonardo bootloader."""
    ids = (getattr(port, "vid", None), getattr(port, "pid", None))
    return ids in _LEONARDO_BOOTLOADER_IDS


def is_candidate(port: Any) -> bool:
    """True when the port can be a programmer: a known USB identity, or one
    of the manufacturer and description strings of a USB-serial board."""
    if classify(port):
        return True
    manufacturer = getattr(port, "manufacturer", None) or ""
    description = getattr(port, "description", None) or ""
    return any(w in manufacturer for w in _MANUFACTURER_WORDS) or any(
        w in description for w in _DESCRIPTION_WORDS
    )


def label(port: Any) -> str:
    """A short, human-readable name of the board on a port."""
    kind = classify(port)
    if kind == KIND_FIRESTARTER:
        product = getattr(port, "product", None) or "Firestarter programmer"
        return f"{product} (Firestarter firmware)"
    if kind == KIND_UNO:
        return "Arduino Uno"
    if kind == KIND_LEONARDO:
        return "Arduino Leonardo"
    if kind == KIND_SERIAL_BRIDGE:
        chip = _SERIAL_BRIDGE_VIDS.get(getattr(port, "vid", None) or 0, "bridge")
        return f"USB serial board ({chip})"
    return getattr(port, "description", None) or "USB serial device"


def serial_number(port: Any) -> str | None:
    """The USB serial number of the port, or None."""
    return getattr(port, "serial_number", None) or None


def firmware_identity(port: Any) -> str | None:
    """The firmware version and board that a Firestarter board announces in
    its USB interface string, for example "3.3.2b6:micropetal", or None.

    The operating system must report the interface string: Linux and macOS
    do, Windows does not. Only firmware that announces it gives a value.
    """
    if classify(port) != KIND_FIRESTARTER:
        return None
    interface = getattr(port, "interface", None) or ""
    return interface if _FIRMWARE_INTERFACE_RE.fullmatch(interface) else None


def _comports() -> list[Any]:
    return list(serial.tools.list_ports.comports())


def _loader_count() -> int:
    """Number of attached PY32 ROM loaders. 0 when hidapi cannot list them."""
    try:
        from firestarter.py32_hid_isp import loader_count

        return loader_count()
    except Exception as e:
        logger.debug(f"Could not list PY32 loaders: {e}")
        return 0


def port_kind(device: str | None) -> str | None:
    """The `classify` result of the listed port `device`, or None."""
    for port in _comports():
        if port.device == device:
            return classify(port)
    return None


def port_present(device: str | None) -> bool:
    """True when the port `device` is listed now."""
    return bool(device) and any(port.device == device for port in _comports())


@dataclass(frozen=True)
class Target:
    """A board that firmware can be installed on.

    `port` is None for a PY32 ROM loader: it is a USB HID device, not a port.
    """

    port: str | None
    kind: str | None
    label: str
    serial: str | None = None
    firmware: str | None = None

    @property
    def is_loader(self) -> bool:
        return self.kind == KIND_LOADER

    def describe(self) -> str:
        return self.label if self.port is None else f"{self.port}  {self.label}"


def list_targets(
    include_ports: bool = True, include_loader: bool = False
) -> list[Target]:
    """The boards on the bus, ports first, sorted by port name."""
    targets: list[Target] = []
    if include_ports:
        ports = sorted(_comports(), key=lambda p: p.device)
        targets += [
            Target(
                p.device,
                classify(p),
                label(p),
                serial=serial_number(p),
                firmware=firmware_identity(p),
            )
            for p in ports
            if is_candidate(p)
        ]
    if include_loader and _loader_count() > 0:
        targets.append(Target(None, KIND_LOADER, _LOADER_LABEL))
    return targets
