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

import serial
import serial.tools.list_ports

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
_PORT_ACCESS_WAIT_S = 1.0
_PORT_POLL_S = 0.1


def _port_names() -> set[str]:
    try:
        return {p.device for p in serial.tools.list_ports.comports()}
    except Exception:
        return set()


def _wait_for(condition, wait_s: float) -> bool:
    deadline = time.monotonic() + wait_s
    while True:
        if condition():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(_PORT_POLL_S)


def _wait_for_new_port(before: set[str], wait_s: float) -> str | None:
    """The first port that is listed after a reset and was not listed before.

    A port that goes away and comes back counts as new: on Linux the
    bootloader often takes the name the sketch had.
    """
    seen = set(before)
    found: list[str] = []

    def new_port() -> bool:
        nonlocal seen
        now = _port_names()
        added = sorted(now - seen)
        if added:
            found.append(added[0])
            return True
        seen &= now
        return False

    return found[0] if _wait_for(new_port, wait_s) else None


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

    def _execute_command(self, options, timeout=30):
        """Execute an avrdude command with the provided options."""
        if len(options) > 0 and self.partno == "atmega32u4":
            port_before = self.port
            if not self._trigger_reset():
                return f"Failed to open port {self.port}.", -1
            options = _with_port(options, port_before, self.port)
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
        no new port shows up, the bootloader is on the same port.
        """
        if not os.path.exists(self.port) and os.name == "posix":
            # An earlier reset left the board in its bootloader on another
            # port. Wait until the sketch takes this port back.
            _wait_for(lambda: self.port in _port_names(), _PORT_RETURN_WAIT_S)
        before = _port_names()
        try:
            serial.Serial(port=self.port, baudrate=1200).close()
        except Exception:
            logger.warning(f"Failed to trigger reset: {self.port}")
            return False
        new_port = _wait_for_new_port(before, _BOOTLOADER_PORT_WAIT_S)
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
