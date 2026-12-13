"""
Project Name: Firestarter
Copyright (c) 2025 Henrik Olsson

Permission is hereby granted under MIT license.
AVRdude Tool Wrapper Module
"""

import logging
import os
import re
import time
from pathlib import Path
from shutil import which
from subprocess import PIPE, CalledProcessError, Popen, TimeoutExpired  # noqa: F401
from typing import Any

import serial
import serial.tools.list_ports

from firestarter import usb_boards

logger = logging.getLogger("Avrdude")


class AvrdudeNotFoundError(FileNotFoundError):
    def __init__(self, message: str = "avrdude was not found.") -> None:
        super().__init__(message)


class AvrdudeConfigNotFoundError(FileNotFoundError):
    def __init__(self, message: str = "avrdude.conf was not found.") -> None:
        super().__init__(message)


# The 1200-baud reset restarts a Leonardo in its bootloader, which can come up
# on another port (always on Windows and macOS, sometimes on Linux).
_BOOTLOADER_PORT_WAIT_S = 5.0
# The bootloader leaves after about 8 s and the sketch takes the port back.
_PORT_RETURN_WAIT_S = 9.0
# After avrdude ends, the bootloader port goes away within about 1 s.
_BOOTLOADER_LEAVE_WAIT_S = 2.0
_PORT_ACCESS_WAIT_S = 1.0
_PORT_POLL_S = 0.1
# pyserial can fail to list the ports while a device re-enumerates.
_LIST_ATTEMPTS = 5


def _usb_location(info) -> str | None:
    """The USB hub path of a port, without the interface part.

    It stays the same when a board restarts in its bootloader and when the
    sketch comes back, also when the port name changes.
    """
    location = getattr(info, "location", None)
    return location.split(":")[0] if location else None


def _ports() -> dict[str, Any] | None:
    """The listed ports, by name. None when the list fails."""
    for _ in range(_LIST_ATTEMPTS):
        try:
            return {p.device: p for p in serial.tools.list_ports.comports()}
        except Exception:
            time.sleep(_PORT_POLL_S)
    return None


def _is_other_device(info) -> bool:
    """True when the USB identity of a port is known and is not the Leonardo
    bootloader, for example an Uno, a USB-serial bridge or a Leonardo sketch.

    A port with an unknown identity is not another device: a 32U4 clone can
    have a bootloader with another USB identity.
    """
    return usb_boards.classify(info) is not None and not (
        usb_boards.is_leonardo_bootloader(info)
    )


def _wait_for(condition, wait_s: float) -> bool:
    deadline = time.monotonic() + wait_s
    while True:
        if condition():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(_PORT_POLL_S)


def _wait_for_new_port(
    before: dict[str, Any], wait_s: float, location: str | None
) -> str | None:
    """The first port that is listed after a reset and was not listed before.

    A port that goes away and comes back counts as new: on Linux the
    bootloader often takes the name the sketch had. When the USB location of
    the board is known, only a port at that location counts, so another board
    that is plugged in at that time is never taken. A port whose USB identity
    is another device (not the Leonardo bootloader) is never taken either.
    """
    seen = set(before)
    found: list[str] = []

    def new_port() -> bool:
        nonlocal seen
        now = _ports()
        if now is None:
            return False
        added = sorted(
            d
            for d, info in now.items()
            if d not in seen
            and (not location or _usb_location(info) == location)
            and not _is_other_device(info)
        )
        if added:
            found.append(added[0])
            return True
        seen &= set(now)
        return False

    return found[0] if _wait_for(new_port, wait_s) else None


def _wait_for_port_at(location: str, wait_s: float) -> str | None:
    """The port at a USB location, once it is listed."""
    found: list[str] = []

    def listed() -> bool:
        now = _ports() or {}
        at = sorted(d for d, info in now.items() if _usb_location(info) == location)
        if at:
            found.append(at[0])
        return bool(at)

    return found[0] if _wait_for(listed, wait_s) else None


def _can_open(port: str) -> bool:
    """udev gives access to a new tty a moment after it is listed."""
    return (
        os.name != "posix"
        or not os.path.exists(port)
        or os.access(port, os.R_OK | os.W_OK)
    )


class Avrdude:
    """
    A wrapper class for interacting with the Avrdude command-line utility.
    It helps in finding the Avrdude executable, managing its configuration file,
    retrieving its version, and executing commands for flashing firmware
    or testing connections to AVR microcontrollers.
    """

    def __init__(
        self,
        partno,
        programmer_id,
        baud_rate,
        port,
        avrdude_config_path=None,
        avrdude_path=None,
        verbose=False,
    ):
        self.verbose = verbose
        self.partno = partno
        self.programmer_id = programmer_id
        self.baud_rate = baud_rate
        self.port = port
        self._usb_location = None
        self.command = self._find_avrdude_path(avrdude_path)
        self.version = self._get_avrdude_version()
        if self.version is not None and self.version >= 7.0:
            self.config = None
        elif self.version is None and not avrdude_config_path:
            # An unknown version: use avrdude.conf when it is there, else let
            # avrdude find its own.
            try:
                self.config = self._configure_avrconf(None)
            except AvrdudeConfigNotFoundError:
                self.config = None
        else:
            self.config = self._configure_avrconf(avrdude_config_path)
        logger.debug(f"Initialized Avrdude on port: {self.port}")

    def _find_avrdude_path(self, avrdude_path):
        """Find the avrdude executable path."""
        executable = "avrdude"
        paths_to_check = [
            avrdude_path,
            Path(avrdude_path) / executable if avrdude_path else None,
            which(executable),
        ]
        for path in paths_to_check:
            if path and which(str(path)):
                return which(str(path))
        where = f" at {avrdude_path} or" if avrdude_path else ""
        raise AvrdudeNotFoundError(f"avrdude was not found{where} on PATH.")

    def _configure_avrconf(self, confpath):
        """Configure the avrdude configuration file path."""
        if not confpath:
            confpath = os.path.dirname(self.command)

        avrconf = Path(confpath)
        if avrconf.name.endswith("avrdude.conf"):
            candidates = [avrconf]
        else:
            # The Arduino IDE keeps avrdude in bin/ and avrdude.conf in etc/.
            candidates = [
                avrconf / "avrdude.conf",
                avrconf.parent / "etc" / "avrdude.conf",
            ]
        for candidate in candidates:
            if candidate.exists():
                return candidate
        raise AvrdudeConfigNotFoundError(
            f"avrdude.conf was not found in {confpath}. avrdude "
            f"{self.version} needs it."
        )

    def _get_avrdude_version(self):
        """Retrieve and validate the avrdude version."""
        stderr, _ = self._execute_command([])
        match = re.search(
            r"avrdude\s+version\s+(\d+\.\d+(\.\d+)?)", stderr, re.IGNORECASE
        )
        if match:
            version = match.group(1)
            logger.debug(f"avrdude version: {version}")
            return float(version)
        logger.warning("Could not determine avrdude version.")
        return None

    def _wait_for_sketch(self) -> None:
        """After a reset, follow the board to the port its sketch comes back on.

        The sketch can take another name than it had before the reset. Only
        when the USB location of the board is known.
        """
        location = getattr(self, "_usb_location", None)
        if not location:
            return
        bootloader_port = self.port
        _wait_for(
            lambda: bootloader_port not in (_ports() or {bootloader_port: None}),
            _BOOTLOADER_LEAVE_WAIT_S,
        )
        sketch_port = _wait_for_port_at(location, _PORT_RETURN_WAIT_S)
        if sketch_port:
            self.port = sketch_port
            _wait_for(lambda: _can_open(sketch_port), _PORT_ACCESS_WAIT_S)

    def _execute_command(self, options, timeout=30):
        """Execute an avrdude command with the provided options.

        A 32U4 is reset into its bootloader first. Afterwards `self.port` is
        the port the sketch came back on.
        """
        reset = len(options) > 0 and self.partno == "atmega32u4"
        if reset:
            port_before = self.port
            if not self._trigger_reset():
                return f"Failed to open port {self.port}.", -1
            options = _with_port(options, port_before, self.port)
        output, returncode = self._run(options, timeout)
        if reset:
            self._wait_for_sketch()
        return output, returncode

    def _run(self, options, timeout):
        cmd = [self.command] + options

        logger.debug(f"Executing command: {' '.join(cmd)}")
        process = Popen(cmd, stdout=PIPE, stderr=PIPE, stdin=PIPE)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
            returncode = process.returncode
        except TimeoutExpired as e:
            process.kill()
            stderr = e.stderr or b""
            returncode = -1
        output = stderr.decode("ISO-8859-1")
        if self.verbose:
            for line in output.splitlines():
                logger.debug(f"avrdude: {line}")
        return output, returncode

    def _trigger_reset(self):
        """Restart a 32U4 in its bootloader (open the port at 1200 baud).

        Follows the bootloader to its port and sets `self.port` to it. When
        no new port shows up, the bootloader is on the same port. A port that
        already is the Leonardo bootloader gets no reset.
        """
        if not os.path.exists(self.port) and os.name == "posix":
            # An earlier reset left the board in its bootloader on another
            # port. Wait until the sketch takes this port back.
            _wait_for(lambda: self.port in (_ports() or {}), _PORT_RETURN_WAIT_S)
        before = _ports() or {}
        selected = before.get(self.port)
        self._usb_location = _usb_location(selected) if selected is not None else None
        if selected is not None and usb_boards.is_leonardo_bootloader(selected):
            logger.debug(f"{self.port} is already in the bootloader.")
            port = self.port
            _wait_for(lambda: _can_open(port), _PORT_ACCESS_WAIT_S)
            return True
        try:
            serial.Serial(port=self.port, baudrate=1200).close()
        except Exception:
            logger.warning(f"Failed to trigger reset: {self.port}")
            return False
        new_port = _wait_for_new_port(
            before, _BOOTLOADER_PORT_WAIT_S, self._usb_location
        )
        if new_port:
            if new_port != self.port:
                logger.info(f"The bootloader is on {new_port}.")
            self.port = new_port
            _wait_for(lambda: _can_open(new_port), _PORT_ACCESS_WAIT_S)
        return True

    def build_options(self, extra_flags=None):
        """Build common avrdude command-line options."""
        options = [
            "-p",
            self.partno,
            "-c",
            self.programmer_id,
            "-b",
            str(self.baud_rate),
            "-P",
            self.port,
        ]
        if self.verbose:
            options.insert(0, "-v")
        if self.config:
            options += ["-C", str(self.config.absolute())]
        if extra_flags:
            options += extra_flags
        return options

    def flash_firmware(self, hex_file, extra_flags=None):
        """Flash firmware to the microcontroller."""
        options = self.build_options(extra_flags) + [
            "-D",
            "-U",
            f"flash:w:{hex_file}:i",
        ]
        return self._execute_command(options)

    def test_connection(self, extra_flags=None, timeout=30):
        """Test the connection to the microcontroller."""
        options = self.build_options(extra_flags)
        return self._execute_command(options, timeout=timeout)


def _with_port(options: list[str], old: str, new: str) -> list[str]:
    """The options with the value of `-P` changed from `old` to `new`."""
    if old == new:
        return options
    result = list(options)
    for i in range(len(result) - 1):
        if result[i] == "-P" and result[i + 1] == old:
            result[i + 1] = new
    return result
