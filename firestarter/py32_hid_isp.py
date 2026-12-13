"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Firmware install over the PY32F07x factory USB-HID ISP bootloader.

The MicroPetal Uno has no DFU bootloader. With BOOT0 pulled high at reset, the
PY32F071's ROM loader enumerates as a USB HID device (VID:PID ffff:0448) and
speaks the PUYA serial bootloader protocol (an STM32 AN3155 dialect) inside
64-byte HID reports. This module implements the subset that an install needs:
sync, GET, GET ID, READ MEMORY, WRITE MEMORY, mass ERASE and GO.

The report framing mirrors puyaisp (Stefan Wagner, MIT,
https://github.com/wagiminator/MCU-Flash-Tools), which is the uploader that
the MicroPetal Uno has been flashed with on the bench.

An install keeps everything that is not the application:

* The top `CONFIG_REGION_SIZE` bytes (0x0801E000) hold the firmware's saved
  configuration. The ROM loader only offers a mass erase, so the region is read
  before the erase, written back after it and verified.
* The option bytes are never written. They are read before and after the
  install, and the install fails if they changed.
* The whole flash is read before the erase and handed back to the caller, so a
  sketch or an older image can be restored if anything goes wrong.

hidapi installs with firestarter. It is imported lazily, so that commands that
do not install MicroPetal firmware never load it. On Linux the hidapi wheel
has two backends with the same API. This module uses `hidraw`, which opens the
loader's /dev/hidraw* node. The other backend, `hid`, goes through libusb and
needs write access to the /dev/bus/usb node, which only root has without a
udev rule.
"""

from __future__ import annotations

import importlib
import logging
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from firestarter.py32_image import (
    APP_REGION_END,
    CONFIG_REGION_SIZE,
    FLASH_BASE,
    FLASH_SIZE,
    ImageError,
    load_image,
)

logger = logging.getLogger("Py32HidIsp")

# USB identity of the PY32F07x ROM loader in HID mode.
HID_ISP_VID = 0xFFFF
HID_ISP_PID = 0x0448

# Bootloader product ID that GET ID returns for PY32F07x/F040.
CHIP_PID_PY32F07X = 0x0448

REPORT_SIZE = 64
BLOCK_SIZE = 128  # READ/WRITE MEMORY carry at most this many bytes

OPTION_ADDR = 0x1FFF3100
OPTION_SIZE = 32
CONFIG_REGION_START = APP_REGION_END

CMD_GET = 0x00
CMD_GET_ID = 0x02
CMD_READ = 0x11
CMD_GO = 0x21
CMD_WRITE = 0x31
CMD_ERASE = 0x44

REPLY_ACK = 0x79
REPLY_NACK = 0x1F
REPLY_BUSY = 0xAA
SYNC = 0x7F

_HID_TIMEOUT_MS = 5000
_ERASE_TIMEOUT_S = 10.0

MICROPETAL_WIKI_URL = "https://github.com/henols/firestarter/wiki/MicroPetal-Uno"

BOOTLOADER_HELP = (
    "Put the MicroPetal Uno in its factory bootloader: remove every chip from "
    "the socket, disconnect USB, fit the BOOT jumper, then reconnect USB. After "
    "the install, disconnect USB, remove the BOOT jumper and reconnect. The "
    f"jumper position is on the wiki page: {MICROPETAL_WIKI_URL}"
)


class HidIspError(Exception):
    """Base class for every failure in this module."""


class HidapiMissingError(HidIspError):
    """The hidapi package is not importable."""


class HidIspDeviceNotFoundError(HidIspError):
    """No PY32 ROM loader is on the bus, or more than one is."""


class HidIspAccessError(HidIspError):
    """A PY32 ROM loader is attached, but it cannot be opened."""


class HidIspProtocolError(HidIspError):
    """The loader refused a command or answered something unexpected."""


class HidIspVerifyError(HidIspError):
    """A readback after the write did not match what was written."""


class HidDevice(Protocol):
    """The part of the hidapi `hid.device` API that this module uses."""

    def write(self, data: bytes) -> int: ...

    def read(self, size: int, timeout_ms: int = 0) -> list[int]: ...

    def close(self) -> None: ...


_HIDAPI_REQUIREMENT = "hidapi>=0.14"

# pipx writes this file in the root of every venv it manages.
_PIPX_METADATA_FILE = "pipx_metadata.json"


def _install_command(requirement: str) -> str:
    """Return the command that installs `requirement` into the running environment.

    Under pipx, a plain ``pip install`` reaches a different environment, so the
    command is ``pipx inject`` with the name of the pipx venv.
    """
    prefix = Path(sys.prefix)
    if (prefix / _PIPX_METADATA_FILE).is_file():
        return f"pipx inject {prefix.name} '{requirement}'"
    return f"pip install '{requirement}'"


# A udev rule that gives the logged-in user access to the loader's hidraw node.
UDEV_RULE = (
    'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="ffff", ATTRS{idProduct}=="0448", '
    'MODE="0660", TAG+="uaccess"'
)
UDEV_RULE_FILE = "/etc/udev/rules.d/70-micropetal.rules"
# One command that installs the rule and applies it. The rule has no single
# quote, so it can go in single quotes.
UDEV_INSTALL_COMMAND = (
    f"echo '{UDEV_RULE}' | sudo tee {UDEV_RULE_FILE} && "
    "sudo udevadm control --reload-rules && sudo udevadm trigger"
)


def _is_linux() -> bool:
    return sys.platform.startswith("linux")


def _require_hid() -> Any:
    """Import the hidapi backend. On Linux, prefer `hidraw` to the libusb `hid`.

    The libusb backend needs write access to the /dev/bus/usb node of the
    loader, which a normal user does not have. The hidraw node usually gives
    the logged-in user access. Both backends have the same API.
    """
    names = ("hidraw", "hid") if _is_linux() else ("hid",)
    error: ImportError | None = None
    for name in names:
        try:
            return importlib.import_module(name)
        except ImportError as e:
            error = error or e
    raise HidapiMissingError(
        "Installing firmware on the MicroPetal Uno needs the hidapi package, "
        "which installs with firestarter. This installation does not have it. "
        f"Install it with: {_install_command(_HIDAPI_REQUIREMENT)}"
    ) from error


def _access_message(path: object, error: OSError) -> str:
    """Why the attached loader could not be opened, and how to fix it."""
    if isinstance(path, bytes):
        path = path.decode(errors="replace")
    message = (
        f"The PY32 bootloader is attached, but it cannot be opened ({path}: {error})."
    )
    if _is_linux():
        return (
            f"{message} Your user has no read and write access to it. This "
            "command installs a udev rule that gives access. Run it, then "
            "reconnect the board:\n"
            f"  {UDEV_INSTALL_COMMAND}"
        )
    return f"{message} Close any other program that uses it, then reconnect the board."


def open_loader() -> tuple[HidDevice, str]:
    """Open the one attached PY32 ROM loader. Returns (device, serial)."""
    hid = _require_hid()
    found = list(hid.enumerate(HID_ISP_VID, HID_ISP_PID))
    if not found:
        raise HidIspDeviceNotFoundError(
            f"No PY32 bootloader (USB HID {HID_ISP_VID:04x}:{HID_ISP_PID:04x}) "
            f"was found. {BOOTLOADER_HELP}"
        )
    if len(found) > 1:
        raise HidIspDeviceNotFoundError(
            f"{len(found)} PY32 bootloaders are attached. Connect only the board "
            "to install on."
        )
    info = found[0]
    device = hid.device()
    try:
        device.open_path(info["path"])
    except OSError as e:
        raise HidIspAccessError(_access_message(info["path"], e)) from e
    try:
        device.set_nonblocking(False)
    except Exception:  # not every hidapi build has it; blocking is the default
        pass
    return device, str(info.get("serial_number") or "")


def loader_count() -> int:
    """Number of attached PY32 ROM loaders. Raises HidapiMissingError."""
    hid = _require_hid()
    return len(hid.enumerate(HID_ISP_VID, HID_ISP_PID))


def loader_present() -> bool:
    """True when a PY32 ROM loader is on the bus. Never raises."""
    try:
        return loader_count() > 0
    except Exception:
        return False


# The ROM touch: firmware with RURP_MICROPETAL_ROM_TOUCH resets into the ROM
# loader when the host sets the port to 1200 baud and drops DTR. A normal
# close at 250000 baud does nothing. On the bench the loader enumerates about
# 0.7 s after the touch.
ROM_TOUCH_BAUD = 1200
_LOADER_WAIT_S = 5.0
_APP_WAIT_S = 5.0
_POLL_S = 0.1


def _wait_until(condition: Callable[[], bool], wait_s: float) -> bool:
    deadline = time.monotonic() + wait_s
    while True:
        if condition():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL_S)


def request_loader(port: str, wait_s: float = _LOADER_WAIT_S) -> bool:
    """Ask the firmware on `port` to restart in its ROM loader (the ROM touch).

    Only call this for a port whose firmware identified itself as a
    MicroPetal: on a Leonardo the same 1200-baud touch starts its bootloader.
    True when exactly one loader is attached within `wait_s`. Raises
    HidapiMissingError (hidapi cannot list the loader); never raises otherwise.

    udev gives the user access to the loader's hidraw node a moment after the
    node appears, so wait until the loader opens. A loader that is listed but
    never opens also gives True: the flasher then reports the access error.
    """
    import serial

    try:
        link = serial.Serial()
        link.port = port
        link.baudrate = ROM_TOUCH_BAUD
        link.dtr = True
        link.open()
        try:
            time.sleep(0.1)
            link.dtr = False  # DTR high -> low at 1200 baud
            time.sleep(0.05)
        finally:
            link.close()
    except (serial.SerialException, OSError, ValueError) as e:
        logger.debug(f"ROM touch on {port} failed: {e}")
        return False

    def loader_opens() -> bool:
        try:
            device, _ = open_loader()
        except HidapiMissingError:
            raise
        except Exception:
            return False
        device.close()
        return True

    if _wait_until(loader_opens, wait_s):
        return True
    try:
        return loader_count() == 1
    except HidapiMissingError:
        raise
    except Exception:
        return False


def app_port_present() -> bool:
    """True when a serial port of the Firestarter firmware is listed and the
    user can open it. Never raises.

    udev gives access to a new port a moment after the port appears. On
    Windows the port name (COM5) is not a path, so only the listing counts.
    """
    try:
        import serial.tools.list_ports

        from firestarter.usb_boards import FIRMWARE_USB_MANUFACTURER

        return any(
            FIRMWARE_USB_MANUFACTURER in (port.manufacturer or "")
            and (os.name != "posix" or os.access(port.device, os.R_OK | os.W_OK))
            for port in serial.tools.list_ports.comports()
        )
    except Exception:
        return False


def wait_for_app(wait_s: float = _APP_WAIT_S) -> bool:
    """True when the firmware's serial port appears within `wait_s`."""
    return _wait_until(app_port_present, wait_s)


def check_image(image_path: str) -> tuple[int, bytes]:
    """Load the image and check that it fits the application region, with no
    device. Returns (base, payload).

    `Py32HidIspFlasher.flash` uses it. Run it before the ROM touch too, so a
    bad image does not leave the board in its loader. Raises ImageError, or
    OSError when the file cannot be read.
    """
    base, payload = load_image(image_path)
    Py32HidIspFlasher._check_envelope(base, len(payload))
    return base, payload


@dataclass
class InstallResult:
    image_bytes: int
    previous_flash: bytes
    config_restored: bool
    elapsed_s: float


class Py32HidIspFlasher:
    """Install an application image through the PY32F07x ROM HID loader."""

    def __init__(
        self,
        opener: Callable[[], tuple[HidDevice, str]] | None = None,
        timeout_ms: int = _HID_TIMEOUT_MS,
    ) -> None:
        # Looked up at call time, so a test can replace `open_loader`.
        self._opener = opener or (lambda: open_loader())
        self._timeout_ms = timeout_ms
        self._dev: HidDevice | None = None
        self.serial = ""

    # ------------------------------------------------------------------ public

    def flash(
        self,
        image_path: str,
        backup: Callable[[bytes], None] | None = None,
    ) -> InstallResult:
        """Write `image_path` and start it. Raises HidIspError on any failure.

        `backup` receives the complete flash contents read before the erase. It
        runs before anything is erased, and an exception in it aborts the
        install.
        """
        base, payload = check_image(image_path)
        image = _pad4(payload)

        start = time.time()
        self._dev, self.serial = self._opener()
        try:
            self._sync()
            chip = self._get_id()
            if chip != CHIP_PID_PY32F07X:
                raise HidIspProtocolError(
                    f"The bootloader reports chip ID 0x{chip:04x}, not a PY32F07x "
                    f"(0x{CHIP_PID_PY32F07X:04x}). Refusing to install."
                )
            options = self._read_options()
            previous = self._read(FLASH_BASE, FLASH_SIZE)
            if backup is not None:
                backup(previous)
            config = previous[CONFIG_REGION_START - FLASH_BASE :]
            keep_config = any(b != 0xFF for b in config)

            logger.info("Erasing flash...")
            self._mass_erase()
            logger.info(f"Writing {len(payload)} bytes...")
            self._write(FLASH_BASE, image)
            if keep_config:
                self._write(CONFIG_REGION_START, config)

            if self._read(FLASH_BASE, len(image)) != image:
                raise HidIspVerifyError(
                    "The flash readback does not match the image. The board is "
                    "not running Firestarter. Run the install again."
                )
            if keep_config and self._read(CONFIG_REGION_START, len(config)) != config:
                raise HidIspVerifyError(
                    "The saved configuration did not read back as written. The "
                    "flash backup from before the install has a copy."
                )
            if self._read_options() != options:
                raise HidIspVerifyError(
                    "The option bytes changed during the install. Check the "
                    "board before using it."
                )
            self._go(FLASH_BASE)
        finally:
            self._close()
        return InstallResult(
            image_bytes=len(payload),
            previous_flash=previous,
            config_restored=keep_config,
            elapsed_s=time.time() - start,
        )

    # ---------------------------------------------------------------- checks

    @staticmethod
    def _check_envelope(base: int, length: int) -> None:
        if base != FLASH_BASE:
            raise ImageError(
                f"The image starts at 0x{base:08X}. The MicroPetal Uno application "
                f"starts at 0x{FLASH_BASE:08X}."
            )
        if length == 0 or base + length > APP_REGION_END:
            raise ImageError(
                f"The image ({length} bytes) does not fit the application region "
                f"0x{FLASH_BASE:08X}..0x{APP_REGION_END:08X}. The top "
                f"{CONFIG_REGION_SIZE // 1024} KiB hold the saved configuration."
            )

    # -------------------------------------------------------------- transport

    @property
    def _device(self) -> HidDevice:
        if self._dev is None:
            raise HidIspProtocolError("The bootloader is not open.")
        return self._dev

    def _close(self) -> None:
        if self._dev is not None:
            try:
                self._dev.close()
            finally:
                self._dev = None

    def _dev_write(self, data: bytes) -> int:
        try:
            return self._device.write(data)
        except OSError as e:
            raise HidIspProtocolError(
                f"USB error talking to the bootloader: {e}"
            ) from e

    def _dev_read(self, size: int, timeout_ms: int) -> bytes:
        try:
            return bytes(self._device.read(size, timeout_ms))
        except OSError as e:
            raise HidIspProtocolError(
                f"USB error talking to the bootloader: {e}"
            ) from e

    def _report(self, data: bytes) -> None:
        report = bytes(data) + bytes(REPORT_SIZE - len(data))
        written = self._dev_write(bytes([0]) + report)
        if written < REPORT_SIZE:
            raise HidIspProtocolError("Short HID write to the bootloader.")

    def _send(self, data: bytes) -> None:
        for offset in range(0, len(data), REPORT_SIZE):
            self._report(data[offset : offset + REPORT_SIZE])

    def _receive(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            report = self._dev_read(REPORT_SIZE, self._timeout_ms)
            if not report:
                break
            data += report[: size - len(data)]
        return data

    def _reply(self) -> int | None:
        reply = self._receive(1)
        return reply[0] if reply else None

    def _command(self, command: int) -> None:
        self._send(bytes([command, command ^ 0xFF]))
        reply = self._reply()
        if reply != REPLY_ACK:
            raise HidIspProtocolError(
                f"The bootloader refused command 0x{command:02X} (reply {_fmt(reply)})."
            )

    def _address(self, address: int) -> None:
        stream = address.to_bytes(4, "big")
        parity = stream[0] ^ stream[1] ^ stream[2] ^ stream[3]
        self._send(stream + bytes([parity]))
        reply = self._reply()
        if reply != REPLY_ACK:
            raise HidIspProtocolError(
                f"The bootloader refused address 0x{address:08X} (reply {_fmt(reply)})."
            )

    # ------------------------------------------------------------- protocol

    def _sync(self) -> None:
        for _ in range(8):  # drain stale input reports
            try:
                if not self._device.read(REPORT_SIZE, 10):
                    break
            except Exception:
                break
        self._report(bytes([SYNC]) * REPORT_SIZE)
        reply = self._reply()
        # NACK means the loader was already synchronised.
        if reply not in (REPLY_ACK, REPLY_NACK):
            raise HidIspProtocolError(
                f"The PY32 bootloader did not answer the sync (reply {_fmt(reply)})."
            )

    def _info(self, command: int) -> bytes:
        """GET-style command: ACK report, then one report [n, n+1 bytes, ACK]."""
        self._command(command)
        report = self._dev_read(REPORT_SIZE, self._timeout_ms)
        if not report:
            raise HidIspProtocolError(f"No reply to command 0x{command:02X}.")
        size = report[0]
        if len(report) <= size + 2 or report[size + 2] != REPLY_ACK:
            raise HidIspProtocolError(f"Short reply to command 0x{command:02X}.")
        return report[1 : size + 2]

    def _get_id(self) -> int:
        version = self._info(CMD_GET)[0]
        logger.debug(f"PY32 bootloader version {version >> 4}.{version & 0x0F}")
        return int.from_bytes(self._info(CMD_GET_ID), "big")

    def _read(self, address: int, size: int) -> bytes:
        data = bytearray()
        while size > 0:
            block = min(size, BLOCK_SIZE)
            try:
                self._command(CMD_READ)
            except HidIspProtocolError as e:
                raise HidIspProtocolError(
                    "The bootloader refused to read the flash. The chip is "
                    "probably read-protected. Firestarter does not remove read "
                    "protection."
                ) from e
            self._address(address)
            self._command(block - 1)
            chunk = self._receive(block)
            if len(chunk) != block:
                raise HidIspProtocolError(
                    f"Short read at 0x{address:08X} ({len(chunk)} of {block} bytes)."
                )
            data += chunk
            address += block
            size -= block
        return bytes(data)

    def _read_options(self) -> bytes:
        return self._read(OPTION_ADDR, OPTION_SIZE)

    def _write(self, address: int, data: bytes) -> None:
        for offset in range(0, len(data), BLOCK_SIZE):
            block = data[offset : offset + BLOCK_SIZE]
            if all(b == 0xFF for b in block):
                continue  # erased flash already reads 0xFF
            parity = len(block) - 1
            for b in block:
                parity ^= b
            self._command(CMD_WRITE)
            self._address(address + offset)
            self._send(bytes([len(block) - 1]))
            self._send(block + bytes([parity]))
            reply = self._reply()
            if reply != REPLY_ACK:
                raise HidIspProtocolError(
                    f"Write refused at 0x{address + offset:08X} (reply {_fmt(reply)})."
                )

    def _mass_erase(self) -> None:
        self._command(CMD_ERASE)
        self._send(b"\xff\xff")
        self._send(b"\x00")
        deadline = time.monotonic() + _ERASE_TIMEOUT_S
        while time.monotonic() < deadline:
            reply = self._reply()
            if reply in (REPLY_BUSY, None):
                continue
            if reply == REPLY_ACK:
                return
            break
        raise HidIspProtocolError("The bootloader did not finish the erase.")

    def _go(self, address: int) -> None:
        self._command(CMD_GO)
        self._address(address)


def _pad4(data: bytes) -> bytes:
    remainder = len(data) % 4
    return data + b"\xff" * (4 - remainder) if remainder else data


def _fmt(reply: int | None) -> str:
    return "none" if reply is None else f"0x{reply:02X}"
