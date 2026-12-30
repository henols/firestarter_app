"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Serial Communication Module
"""

import logging
import os
import re
import struct
import time
from collections.abc import Callable, Generator
from typing import Any, Optional

import serial
import serial.serialutil
import serial.tools.list_ports

import firestarter.codec as codec
import firestarter.command_codec as command_codec
import firestarter.command_frame as cf
import firestarter.flash4_erase_gate as flash4_erase_gate
import firestarter.transport_counters as transport_counters
from firestarter.config import ConfigManager
from firestarter.constants import (
    BAUD_RATE,
    CHIP_VCC_KEY,
    COMMAND_FW_VERSION,
    FLAG_CAN_ERASE,
    FLAG_CHIP_ENABLE,
    FLAG_FORCE,
    FLAG_OUTPUT_ENABLE,
    FLAG_SKIP_ERASE,
    FLAG_VPE_AS_VPP,
    REVISION_0,
    REVISION_1,
    REVISION_2_1,
    SUPPLY_OVERRIDE_KEY,
)
from firestarter.exceptions import (
    FirmwareFrameVersionError,
    FirmwareOutdatedError,
    HardwareRevisionUnsupportedError,
    ProgrammerNotFoundError,
    ProtocolNotImplementedError,
    SerialError,
    SerialTimeoutError,
    SupplyVoltageRefusedError,
)

# Re-exports: test_decoder.py imports MAGIC_PREAMBLE, LogMessage, Response and
# _crc8_ccitt from firestarter.serial_comm. The definitions are in
# frame_parser.py.
from firestarter.frame_parser import (  # noqa: F401  — re-exports for test_decoder.py
    MAGIC_PREAMBLE,
    LogMessage,
    Response,
    _crc8_ccitt,
    _decode_param,
    cobs_encode,
    encode_crc_frame,
)
from firestarter.messages import (
    CATALOG,
    MSG_DATA_BOOT_READY,
    MSG_ERR_BAD_FRAME,
    MSG_ERR_EMPTY_INPUT,
    MSG_ERR_FRAME_VERSION,
    MSG_ERR_PROTOCOL_NOT_IMPLEMENTED,
    MSG_OK_READY,
)
from firestarter.usb_boards import (
    KIND_FIRESTARTER,
    KIND_LEONARDO,
    is_candidate,
    port_kind,
)

logger = logging.getLogger("SerialComm")
rurp_logger = logging.getLogger("RURP")


DEFAULT_SERIAL_TIMEOUT = 1.0  # seconds for read operations
DEFAULT_RESPONSE_TIMEOUT = 10  # seconds for waiting for a specific response
# The longest wait after opening a port that resets the board. Firmware that
# sends MSG_DATA_BOOT_READY at the end of its setup ends the wait early; with
# firmware that does not send it, the full delay elapses.
CONNECTION_STABILIZE_DELAY = 2.0
# The drain window after opening the port and at disconnect: the host reads
# until no byte arrives for this long.
INPUT_DRAIN_WINDOW_S = 0.5
# A board whose MCU has the USB interface does not reset when the port opens,
# and its queued bytes arrive within milliseconds. It gets no settle delay and
# a short drain window. An Uno (USB-serial MCU), a USB-serial bridge and an
# unknown port keep CONNECTION_STABILIZE_DELAY: opening the port resets them.
NATIVE_USB_KINDS = frozenset({KIND_FIRESTARTER, KIND_LEONARDO})
NATIVE_USB_DRAIN_WINDOW_S = 0.1


def is_native_usb_port(port: str) -> bool:
    """True when the USB identity of `port` says that opening it does not
    reset the board. A symlink such as /dev/serial/by-id/... is resolved
    first. A port that is not listed is not native."""
    try:
        kind = port_kind(os.path.realpath(port))
    except Exception as e:  # the identity only saves time; never fail on it
        logger.debug(f"Could not read the USB identity of {port}: {e}")
        return False
    return kind in NATIVE_USB_KINDS


GENERIC_FRAME_DECODE_ERROR_TEXT = CATALOG[MSG_ERR_EMPTY_INPUT].format
SETUP_ACK_RECOVERY_TIMEOUT_S = 2.0

# INIT/MAIN/END are absent here -- they arrive as ID frames via the catalog
# severity-band lookup. The firmware sends OK and DATA as text prefixes.
EXPECTED_PREFIXES = [
    "OK",
    "INFO",
    "DEBUG",
    "ERROR",
    "WARN",
    "DATA",
]
# Prefix regex matches "<PREFIX>: <message>" anywhere in the line. It has no
# leading word-boundary anchor because the Uno's USB-CDC bridge can prepend
# garbage bytes to legitimate response lines: the firmware's data-bus writes
# during programming toggle PD1 (which doubles as UART TX), and the bridge
# captures those toggles as spurious UART frames. After the host's non-printable
# filter, the garbage can leave digits or letters immediately before the real
# prefix (e.g., "...80OK: Req data"). `_parse_response_line` uses the rightmost
# match, which is the real prefix (it always appears at the end of the line,
# before \r\n), not a false positive embedded in the garbage.
PREFIX_REGEX = re.compile(rf"({'|'.join(EXPECTED_PREFIXES)}):(.*)")

NON_RESPONSE_PREFIXES = ["INFO", "DEBUG"]


class SerialCommunicator:
    """
    Manages serial communication with the EPROM programmer hardware.
    It handles port connection, sending commands (including JSON-formatted ones),
    receiving and parsing responses, and error management for serial interactions.
    Includes a class method to find and connect to a compatible programmer
    across available serial ports.
    """

    # Identity fields, declared at CLASS level. __init__ also
    # assigns them, but plenty of call sites never run __init__ — conftest's
    # make_comm builds instances via __new__, and several suites patch __init__
    # to a no-op lambda to avoid opening a real port. _probe_port reads
    # firmware_identity unconditionally, so an instance-only attribute turns
    # every one of those into an AttributeError swallowed by the broad
    # `except Exception` in _probe_port, which degrades to "no programmer
    # found". Class defaults of None keep the gates fail-closed instead.
    firmware_identity: str | None = None
    hw_revision: int | None = None
    supply_vcc_mv: int | None = None
    # The id of an ERROR frame that the caller caused on purpose, so the
    # frame is logged at DEBUG, not ERROR. A read that stops acking at the
    # first mismatch sets it to MSG_ERR_TIMEOUT: the firmware's ack-wait
    # timeout is then the expected end of that read, not a fault. Declared
    # at class level for the same reason as the identity fields above.
    expected_error_id: int | None = None
    # The drain window of this connection (see INPUT_DRAIN_WINDOW_S). Declared
    # at class level for the same reason as the identity fields above.
    drain_window_s: float = INPUT_DRAIN_WINDOW_S

    def __init__(
        self,
        port: str,
        baud_rate: int = int(BAUD_RATE),
        timeout: float = DEFAULT_SERIAL_TIMEOUT,
    ) -> None:
        self.port_name = port
        self.baud_rate = baud_rate
        self.timeout = timeout
        self.connection: serial.Serial | None = None
        self.programmer_info: str | None = None
        # Fault-injection hook — None by default; production path is byte-identical.
        # Set only within dev fault-inject scope; cleared after the single corrupted transfer.
        self._fault_inject_outgoing: Callable[[bytes], bytes] | None = None
        # Not set by any code path: the capacity comes from the MSG_OK_READY
        # ack via firmware_max_chunk.
        self.firmware_buffer_size: int | None = None
        # The firmware advertises effective MAIN-path decode capacity
        # via the MSG_OK_READY operation-setup ack (2-byte big-endian u16 param).
        # Populated by _decode_id_frame override; None until the first MSG_OK_READY
        # with a 2-byte param is decoded. _calculate_buffer_size returns 512 (safe
        # Uno floor) when None; never a FirmwareOutdatedError.
        self.firmware_max_chunk: int | None = None
        # After the 2-byte buffer-size region, the MSG_OK_READY ack carries
        # the effective hardware revision and the firmware identity string, so
        # a single command exchange yields everything the connect-time gates
        # need. Both stay None for a 2-byte ack — and None is a REJECT for
        # the revision gate, never a pass. Populated by _decode_id_frame below.
        #
        # firmware_identity is the raw "<version>:<board>" string; callers
        # wanting the numeric part must strip the board suffix exactly as
        # _probe_port does.
        self.firmware_identity: str | None = None
        self.hw_revision: int | None = None
        # The supply the firmware measured, from the u16 after the version
        # string of the ack. None when the ack has no such field.
        self.supply_vcc_mv: int | None = None
        # Bounded record of every id frame
        # successfully decoded on this connection. Populated by the
        # _decode_id_frame override below. A set of integers only — nothing
        # sized from frame content is ever allocated here, mirroring
        # the defensive posture of the firmware_max_chunk plausibility clamp
        # above. Per-connection instance state, not shared across connections.
        self.seen_message_ids: set[int] = set()
        # The ERROR text of the last setup ack that was not OK, so the port
        # walk can say what the firmware answered instead of only "no
        # programmer found".
        self.setup_refusal: str | None = None

        try:
            logger.debug(
                f"Attempting to connect to {self.port_name} at {self.baud_rate} baud."
            )
            self.connection = serial.Serial(
                port=self.port_name,
                baudrate=self.baud_rate,
                timeout=self.timeout,
            )
            if is_native_usb_port(self.port_name):
                # Opening the port does not reset the board: nothing to wait for.
                self.drain_window_s = NATIVE_USB_DRAIN_WINDOW_S
                logger.debug(f"{self.port_name} is native USB: no settle delay.")
            elif self._wait_for_boot_ready(CONNECTION_STABILIZE_DELAY):
                # The firmware is in its loop and sent all its boot output.
                self.drain_window_s = NATIVE_USB_DRAIN_WINDOW_S
            logger.debug(f"Successfully connected to {self.port_name}.")
        except (
            OSError,
            serial.SerialException,
            serial.serialutil.SerialException,
        ) as e:
            logger.error(f"Failed to open serial port {self.port_name}: {e}")
            self.connection = None
            raise SerialError(f"Could not connect to {self.port_name}: {e}") from e

    def _wait_for_boot_ready(self, timeout: float) -> bool:
        """Wait up to `timeout` seconds for MSG_DATA_BOOT_READY after the port
        open reset the board. True when the frame came. False when the time
        elapsed (firmware that does not send the frame) or the read failed:
        the caller then continues as after a fixed delay."""
        if timeout <= 0 or self.connection is None:
            return False
        original_timeout = self.connection.timeout
        self.connection.timeout = 0.05
        deadline = time.monotonic() + timeout
        try:
            # The reader restarts its own timer after each frame, so the
            # deadline here bounds the total wait.
            while (remaining := deadline - time.monotonic()) > 0:
                for response in self._read_and_parse_lines(remaining):
                    if response.id == MSG_DATA_BOOT_READY:
                        logger.debug(
                            f"{self.port_name}: firmware ready after "
                            f"{timeout - (deadline - time.monotonic()):.2f} s."
                        )
                        return True
                    if time.monotonic() >= deadline:
                        break
            logger.debug(f"{self.port_name}: no ready frame in {timeout} s.")
            return False
        except SerialError as e:
            logger.debug(f"{self.port_name}: read failed while waiting: {e}")
            return False
        finally:
            self.connection.timeout = original_timeout

    def is_connected(self) -> bool:
        """Return True if the underlying serial port is open."""
        return self.connection is not None and self.connection.is_open

    def send_bytes(self, data_bytes: bytes) -> int:
        """Write raw bytes to the serial port and return the byte count written."""
        if not self.is_connected():
            raise SerialError("Not connected.")
        assert self.connection is not None  # narrow for mypy strict
        try:
            written_bytes = self.connection.write(data_bytes)
            self.connection.flush()
            logger.debug(f"Sent {written_bytes} bytes to {self.port_name}.")
            # pyserial's write returns Optional[int]; treat None as 0 for our int contract.
            return written_bytes if written_bytes is not None else 0
        except serial.SerialTimeoutException as e:
            raise SerialTimeoutError(f"Timeout writing to {self.port_name}: {e}") from e
        except serial.SerialException as e:
            raise SerialError(f"Serial error writing to {self.port_name}: {e}") from e

    def send_string(self, data_string: str, encoding: str = "ascii") -> int:
        """Encode `data_string` and send it over the serial port."""
        logger.debug(f"Sending string: {data_string}")
        return self.send_bytes(data_string.encode(encoding))

    def send_command(self, command_dict: dict) -> int:
        """Encode ``command_dict`` as a binary command frame and send it.

        ``command_codec.encode_command`` builds the frame; ``_send_framed``
        adds the CRC8 and the COBS framing. A dict the frame cannot carry
        raises ``CommandEncodeError`` before anything reaches the port.
        """
        self._log_command_details(command_dict)
        return self._send_framed(command_codec.encode_command(command_dict))

    def _send_framed(self, payload: bytes) -> int:
        """Send one command payload as ``COBS(payload + CRC8(payload)) + 0x00``.

        Encode order is LOAD-BEARING: CRC8 is computed over the RAW payload
        FIRST, then the (payload + crc_byte) stream is COBS-encoded as a unit.
        Never COBS-encode first then CRC the body — that would silently break the
        firmware's CRC8 verify.

        The full frame is assembled as a single ``bytes`` object and passed to
        ``send_bytes()`` in ONE call — a split write is forbidden.
        """
        frame = encode_crc_frame(payload)
        # FAULT INJECTION — only active when _fault_inject_outgoing is set.
        # Production path: attribute is None by default → no-op.
        # Hook is set only within fault_inject_cycle / dev fault-inject scope and
        # cleared after the single corrupted transfer.
        if self._fault_inject_outgoing is not None:
            frame = self._fault_inject_outgoing(frame)
        return self.send_bytes(frame)

    def _parse_response_line(self, line_bytes: bytes) -> Response | None:
        """
        Parses a raw byte line from the serial port into a structured Response object.
        It filters non-printable characters and uses a regex to find a known prefix.
        """
        if not line_bytes:
            return None
        # Filters a byte array to extract readable characters.
        res_bytes = bytes(b for b in line_bytes if 32 <= b <= 126)
        line_str = res_bytes.decode("ascii", errors="ignore") if res_bytes else ""
        if not line_str:
            return None

        # Use the RIGHTMOST prefix occurrence — the real response always appears
        # at the end of the line (followed by message + \r\n), and the Uno's
        # USB-CDC bridge can prepend spurious bytes that the printable-ASCII
        # filter doesn't fully strip. Without this, a legitimate "OK: Req data"
        # at the end of a long noisy line can be missed if the garbage happens
        # to contain an earlier "OK:"-like sequence.
        matches = list(PREFIX_REGEX.finditer(line_str))
        if matches:
            match = matches[-1]
            return Response(type=match.group(1), message=match.group(2).strip())

        # No known prefix found, return the raw line as a message with no type
        return Response(type=None, message=line_str)

    def _log_rurp_feedback(self, response: Response) -> None:
        """Logs feedback from the programmer based on the parsed Response object."""
        if not response or not response.type:
            return

        message = response.message
        level = logging.DEBUG
        if response.type == "ERROR":
            if response.id is not None and response.id == self.expected_error_id:
                level = logging.DEBUG
            else:
                level = logging.ERROR
        elif response.type == "WARN":
            level = logging.WARNING
        elif response.type == "INFO":
            # The INFO band logs at logging.INFO, so the firmware report lines
            # that are always sent show at the default verbosity (the root
            # logger sits at INFO).
            #
            # Scoped to the INFO label ONLY. OK, INIT, MAIN, END and DATA are
            # protocol-phase frames and stay on DEBUG -- promoting them floods default
            # output.
            #
            # 0x5B MSG_INFO_HW is in this band: the firmware sends it through an
            # alias whose name says WARN, but its catalog severity is INFO. It is
            # the revision warning, visible at default verbosity because of this
            # arm. Every other INFO id is FLAG_VERBOSE-gated in firmware.
            level = logging.INFO

        # Shorten prefix for debug, full for others
        log_prefix = (
            response.type[:1]
            if rurp_logger.isEnabledFor(logging.DEBUG)
            and response.type in NON_RESPONSE_PREFIXES
            else response.type
        )
        rurp_logger.log(level, f"{log_prefix}: {message}")

    def _decode_id_frame(self, frame_len: int, body: bytes) -> LogMessage | None:
        """Decode one id frame -- see codec.decode_id_frame.

        On MSG_OK_READY with a 2-byte param region, extract the
        big-endian u16 as firmware_max_chunk. A plausibility clamp rejects
        values outside [1, 4096] so a corrupt or hostile ack cannot over-size
        chunks. A 0-byte region leaves it unchanged.

        Every successfully decoded id is recorded into seen_message_ids. A
        firmware build that never emits a given id simply leaves it absent, and
        that absence is exactly what callers key on. Bounded by construction:
        it stores only the id integer, never anything sized from frame content.
        """
        result = codec.decode_id_frame(frame_len, body)
        if result is None:
            transport_counters.record_decode_failure()
        # body layout: [id_byte][params_bytes...][crc_byte]
        if result is not None and len(body) >= 2:
            msg_id = body[0]
            # Record every successfully decoded id, bounded (set of ints).
            self.seen_message_ids.add(msg_id)
            if msg_id == MSG_OK_READY:
                params_bytes = body[1:-1]  # strip id byte and trailing CRC
                # The buffer size occupies the first 2 bytes in BOTH the
                # 2-byte ack and the extended ack, so the length test is >= 2.
                if len(params_bytes) >= 2:
                    value = struct.unpack(">H", params_bytes[:2])[0]
                    # Plausibility clamp: reject values outside [1, 4096].
                    # The largest board buffer is 1536 B (leonardo); 4096 is a
                    # generous ceiling. Values outside this range leave
                    # firmware_max_chunk unset so the 512 floor applies.
                    if 1 <= value <= 4096:
                        self.firmware_max_chunk = value
                # Identity tail: [hw_revision u8][ver_len u8][ver bytes]. A
                # 2-byte ack has no tail, which leaves both attributes None —
                # and None is a reject for the revision gate, never a pass.
                # A truncated or malformed length prefix also leaves
                # firmware_identity None rather than yielding a partial string,
                # so a mangled ack degrades to "refuse", not to "probably fine".
                # The supply tail after the version string: [vcc_mv u16 BE].
                self.supply_vcc_mv = None
                if len(params_bytes) >= 4:
                    self.hw_revision = params_bytes[2]
                    ver_end = 4 + params_bytes[3]
                    if ver_end <= len(params_bytes):
                        self.firmware_identity = params_bytes[4:ver_end].decode(
                            "ascii", errors="replace"
                        )
                    if ver_end + 2 <= len(params_bytes):
                        self.supply_vcc_mv = struct.unpack(
                            ">H", params_bytes[ver_end : ver_end + 2]
                        )[0]
        return result

    def _read_and_parse_lines(self, timeout: float) -> Generator[Response, None, None]:
        """
        Always-on byte-stream reader. A single generator
        handles BOTH text lines (terminated by 0x0A) AND binary
        ID-encoded frames (4-byte magic preamble + length-authoritative
        body + CRC + 0x0A re-sync anchor) through the same yield surface.

        Each read of one byte is appended to a small accumulator. The
        accumulator is dispatched on either:
          - 4-byte tail matching MAGIC_PREAMBLE → flush any preceding
            text via _parse_response_line, then consume `len + body
            + terminator` as a binary frame and dispatch via
            _decode_id_frame.
          - byte 0x0A → flush the accumulator as a text line via
            _parse_response_line.

        Yields Response(type, message) for both paths, so the callers
        (_log_rurp_feedback, expect_ack, get_response, consume_remaining_input)
        read both the same way.

        Resets the timeout on any successfully parsed yield.
        """
        if not self.is_connected():
            raise SerialError("Not connected.")

        accumulator = bytearray()
        start_time = time.time()
        magic_len = len(MAGIC_PREAMBLE)
        while time.time() - start_time < timeout:
            try:
                chunk = self.connection.read(1)  # type: ignore[union-attr]
            except serial.SerialException as e:
                raise SerialError(
                    f"Serial error reading from {self.port_name}: {e}"
                ) from e

            if not chunk:
                # Empty read — pyserial timeout. Do NOT reset start_time;
                # the outer timeout window must still expire.
                time.sleep(0.001)
                continue

            b = chunk[0]
            accumulator.append(b)

            # Magic-preamble match: dispatch preceding text (if any),
            # then consume the binary frame.
            if (
                len(accumulator) >= magic_len
                and bytes(accumulator[-magic_len:]) == MAGIC_PREAMBLE
            ):
                preceding = bytes(accumulator[:-magic_len])
                accumulator.clear()
                if preceding:
                    text_response = self._parse_response_line(preceding)
                    if text_response is not None:
                        self._log_rurp_feedback(text_response)
                        yield text_response
                        start_time = time.time()

                # Read length field (u16 big-endian: 2 bytes MSB then LSB).
                try:
                    len_bytes = self.connection.read(2)  # type: ignore[union-attr]
                except serial.SerialException as e:
                    raise SerialError(
                        f"Serial error reading from {self.port_name}: {e}"
                    ) from e
                if len(len_bytes) < 2:
                    logger.warning(
                        "Magic preamble seen but length bytes not received "
                        "before timeout — re-syncing."
                    )
                    transport_counters.record_resync_length_missing()
                    continue
                frame_len = struct.unpack_from(">H", len_bytes)[0]

                # Read body (`frame_len` bytes: id + params + crc).
                try:
                    body = self.connection.read(frame_len)  # type: ignore[union-attr]
                except serial.SerialException as e:
                    raise SerialError(
                        f"Serial error reading from {self.port_name}: {e}"
                    ) from e
                if len(body) != frame_len:
                    logger.warning(
                        f"Frame body truncated: expected {frame_len} bytes, "
                        f"got {len(body)} — re-syncing."
                    )
                    transport_counters.record_resync_body_truncated()
                    continue

                # Consume the trailing terminator: an anchor, not a
                # delimiter — present but its identity is not enforced.
                try:
                    _terminator = self.connection.read(1)  # type: ignore[union-attr]
                except serial.SerialException as e:
                    raise SerialError(
                        f"Serial error reading from {self.port_name}: {e}"
                    ) from e
                # _terminator is intentionally not checked: the byte is a
                # re-sync anchor, not a delimiter.

                decoded = self._decode_id_frame(frame_len, body)
                if decoded is not None:
                    # Propagate raw-bytes payload for MSG_DATA_CHUNK
                    # and the decoded params of every id frame.
                    response = Response(
                        type=decoded.severity,
                        message=decoded.text,
                        payload=decoded.payload,
                        id=decoded.id,
                        params=decoded.params,
                    )
                    self._log_rurp_feedback(response)
                    yield response
                    start_time = time.time()
                continue

            # Newline → flush accumulator as a text line.
            if b == 0x0A:
                line_bytes = bytes(accumulator)
                accumulator.clear()
                text_resp = self._parse_response_line(line_bytes)
                if text_resp is not None:
                    self._log_rurp_feedback(text_resp)
                    yield text_resp
                    start_time = time.time()
                continue

            # Otherwise: keep accumulating; the byte is already appended.

    def get_response(self, timeout: float = DEFAULT_RESPONSE_TIMEOUT) -> Response:
        """
        Waits for and returns the next significant (i.e., not INFO or DEBUG)
        response from the programmer.
        """
        for response in self._read_and_parse_lines(timeout):
            if response.type and response.type not in NON_RESPONSE_PREFIXES:
                return response

        # If the generator finishes without yielding a significant response, it's a timeout.
        transport_counters.record_response_timeout()
        logger.warning(f"Timeout waiting for a response from {self.port_name}.")
        raise SerialTimeoutError(
            f"Timeout waiting for a significant response from {self.port_name}."
        )

    def expect_ack_response(
        self, timeout: float = DEFAULT_RESPONSE_TIMEOUT
    ) -> Response:
        """Wait for an 'OK' or 'ERROR' response from the programmer and return it.

        A caller that needs the id or the params of the answer reads them
        from the returned Response.
        """
        while True:
            response = self.get_response(timeout)
            if response.type == "OK":
                return response
            elif response.type == "ERROR":
                if response.id == MSG_ERR_PROTOCOL_NOT_IMPLEMENTED:
                    raise ProtocolNotImplementedError(response.message)
                return response
            # Other significant responses are ignored by this loop, which is the intended behavior.

    def expect_ack(
        self, timeout: float = DEFAULT_RESPONSE_TIMEOUT
    ) -> tuple[bool, str | None]:
        """
        Waits for an 'OK' or 'ERROR' response from the programmer.
        """
        response = self.expect_ack_response(timeout)
        return response.type == "OK", response.message

    def send_ack(self) -> None:
        """Send the 'OK' acknowledgement string to the programmer."""
        self.send_string("OK")

    def send_done(self) -> None:
        """Send the 'DONE' completion string to the programmer."""
        self.send_string("DONE")

    def consume_remaining_input(self, timeout: float | None = None) -> None:
        """Consumes and logs any pending input from the serial buffer.

        Reads until no byte arrives for `timeout` seconds. The default is the
        drain window of this connection (`drain_window_s`).
        """
        if not self.is_connected():
            return
        if timeout is None:
            timeout = self.drain_window_s
        assert self.connection is not None  # narrow for mypy strict

        # Temporarily set a short timeout for the underlying serial read
        original_timeout = self.connection.timeout
        self.connection.timeout = 0.05
        try:
            # Simply exhaust the generator with the short timeout
            for _ in self._read_and_parse_lines(timeout):
                pass
        finally:
            self.connection.timeout = original_timeout  # Restore original timeout

    def disconnect(self) -> None:
        """Close the serial port and clear cached programmer info."""
        if self.is_connected():
            try:
                self.consume_remaining_input()
                self.connection.close()  # type: ignore[union-attr]
                logger.debug(f"Disconnected from {self.port_name}.")
            except serial.SerialException as e:
                logger.error(f"Error closing port {self.port_name}: {e}")
            finally:
                self.connection = None
                self.programmer_info = None

    def _log_command_details(self, command_dict: dict) -> None:
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(f"Sending command to programmer: {command_dict}")
            flags = command_dict.get("flags", 0)
            if flags:
                flag_details = []
                if flags & FLAG_FORCE:
                    flag_details.append("Force")
                if flags & FLAG_CAN_ERASE:
                    flag_details.append("CanErase")
                if flags & FLAG_SKIP_ERASE:
                    flag_details.append("SkipErase")
                if flags & FLAG_VPE_AS_VPP:
                    flag_details.append("VPEasVPP")
                if flags & FLAG_CHIP_ENABLE:
                    flag_details.append("ChipEnable")
                if flags & FLAG_OUTPUT_ENABLE:
                    flag_details.append("OutputEnable")
                if flag_details:
                    logger.debug(
                        f"  Flags set: {', '.join(flag_details)} (0x{flags:02X})"
                    )

    @staticmethod
    def _list_potential_ports(
        preferred_port: str | None = None,
        restrict_to_preferred: bool = False,
    ) -> list[str]:
        """Candidate ports to probe, most preferred first.

        `restrict_to_preferred` makes `preferred_port` the ONLY candidate. Set
        it when the operator named the port on this invocation; leave it False
        for a port merely remembered from a previous run.

        A named port must not fall through to other ports: if the named port
        does not answer, the caller would get a DIFFERENT board's identity,
        and the firmware manager would aim that board's release asset at the
        named port, with only avrdude's part-signature check in between (and
        none for two boards that share an MCU).
        """
        ports = []
        if preferred_port:
            if restrict_to_preferred:
                return [preferred_port]
            ports.append(preferred_port)

        system_ports = serial.tools.list_ports.comports()
        for p in system_ports:
            # usb_boards.is_candidate: the Firestarter manufacturer string, the
            # Arduino and USB-serial-bridge VIDs, and the other known strings.
            if p.device not in ports and is_candidate(p):
                ports.append(p.device)

        logger.debug(f"Potential programmer ports found: {ports}")
        return ports

    @staticmethod
    def _is_version_sufficient(
        current_version_str: str, required_version_str: str
    ) -> bool:
        """Compares two version strings. Returns True if current >= required."""
        if not current_version_str or not required_version_str:
            return False
        try:
            # Replace 'x' with a high number for comparison purposes
            current = tuple(
                map(int, current_version_str.lower().replace("x", "999").split("."))
            )
            required = tuple(
                map(int, required_version_str.lower().replace("x", "999").split("."))
            )
            return current >= required
        except (ValueError, AttributeError):
            logger.warning(
                f"Could not parse version string for comparison: '{current_version_str}'"
            )
            return False  # If parsing fails, assume it's not sufficient.

    @staticmethod
    def _validate_firmware_version(
        version_str: str, allow_pre_v12: bool = False
    ) -> None:
        """Pure-policy version guard. Raises FirmwareOutdatedError on reject.

        Owns the complete version-guard policy: strips trailing
        alpha suffix (e.g. ``"3.0.0-dev"`` -> ``"3.0.0"``), parses the major
        version (``ValueError``/``IndexError`` -> ``major=0``), refuses
        ``major < 3`` unless ``allow_pre_v12``, then enforces the 2.0.0 floor
        via ``_is_version_sufficient``. Never reads ``os.environ`` — env-var
        I/O is ``_probe_port``'s job.
        """
        # Strip a trailing suffix before parsing, so a direct caller gets the
        # same result as the wire path, where the [\d.x]+ match in
        # setup_command already drops "-dev".
        version_str = re.sub(r"-.*$", "", version_str)
        try:
            major = int(version_str.split(".")[0])
        except (ValueError, IndexError):
            major = 0
        if major < 3 and not allow_pre_v12:
            raise FirmwareOutdatedError(
                f"Firmware {version_str} is too old for this CLI. "
                f"Install firmware 3.0.0 or later: 'firestarter fw --install'."
            )
        if not SerialCommunicator._is_version_sufficient(version_str, "2.0.0"):
            raise FirmwareOutdatedError(
                f"Firmware version {version_str} is outdated. "
                f"Version 2.0.0 or higher is required. "
                f"Please upgrade the firmware using 'firestarter fw --install'."
            )

    # Bus line 11 is where socket pin 21 lands on the 24-pin RURP wiring, and
    # it is the VPP line for exactly two pinouts — DIP24_2716 and DIP24_2532.
    # Those parts need the 3-position JP4 header (shield Rev 2.2 and later).
    _VPP_LINE_REQUIRING_REV_2_2 = 11
    # The revisions that are known to have no 3-position JP4. The REVISION_2_0
    # byte is a broad bucket that also covers Rev 2.2 (the ADC cannot tell them
    # apart), and REVISION_UNKNOWN, the 0xFF override-absent value and None say
    # nothing. Only a revision that is known to lack the header is refused.
    _REVISIONS_WITHOUT_3_POSITION_JP4 = (REVISION_0, REVISION_1, REVISION_2_1)

    @staticmethod
    def _validate_hardware_revision(
        command_to_send: dict, detected: int | None
    ) -> None:
        """Pure-policy shield-revision check. Raises on reject, returns on pass.

        Only chips whose bus-config routes VPP to bus line 11 are checked, and
        only a revision that is known to have no 3-position JP4 is refused.
        """
        bus_config = command_to_send.get("bus-config") or {}
        if bus_config.get("vpp-pin") != SerialCommunicator._VPP_LINE_REQUIRING_REV_2_2:
            return
        if detected not in SerialCommunicator._REVISIONS_WITHOUT_3_POSITION_JP4:
            return

        raise HardwareRevisionUnsupportedError(
            f"This chip routes VPP to socket pin 21, which needs the 3-position "
            f"JP4 header (RURP shield Rev 2.2 and later). The programmer "
            f"reports revision 0x{detected:02X}, which has no such header, so "
            f"it cannot route VPP there.\n"
            f"If this board really is a Rev 2.2 or 2.3, set it once with "
            f"'firestarter config --rev 4' (4 = Rev 2.2, 5 = Rev 2.3).",
            detected=detected,
        )

    # A chip with an operating VCC below this is a 3 V part (the database's
    # lowest row is 3.0 V); at or above it, a 5 V part.
    _CHIP_5V_MIN_MV = 4500
    # Supply bands. A reading at or above 4.0 V is a 5 V supply, at or below
    # 3.6 V a 3.3 V supply. A reading between them, or 0 (the firmware could
    # not measure it), is neither.
    _SUPPLY_5V_MIN_MV = 4000
    _SUPPLY_3V3_MAX_MV = 3600

    @staticmethod
    def _validate_supply_vcc(command_to_send: dict, supply_mv: int | None) -> None:
        """Pure-policy supply check. Raises on reject, returns on pass.

        Compares the chip's operating VCC (`CHIP_VCC_KEY`) with the supply the
        firmware measured. A command without a chip VCC is not checked. With
        no reading in the ack a 5 V supply is assumed. `FLAG_FORCE` or a true
        `SUPPLY_OVERRIDE_KEY` turns a refusal into a warning. The refusal text
        names no override: each caller has its own (the CLI adds the hint for
        a command that has --force).
        """
        chip_mv = command_to_send.get(CHIP_VCC_KEY)
        if not chip_mv:
            return
        chip_is_5v = chip_mv >= SerialCommunicator._CHIP_5V_MIN_MV
        if supply_mv is None or supply_mv >= SerialCommunicator._SUPPLY_5V_MIN_MV:
            if chip_is_5v:
                return
            supply_text = (
                "the programmer reported no supply reading, so a 5V supply is assumed"
                if supply_mv is None
                else f"the programmer supplies {supply_mv / 1000:.2f}V"
            )
        elif 0 < supply_mv <= SerialCommunicator._SUPPLY_3V3_MAX_MV:
            if not chip_is_5v:
                return
            supply_text = f"the programmer supplies {supply_mv / 1000:.2f}V"
        elif supply_mv == 0:
            supply_text = "the programmer could not measure its supply"
        else:
            supply_text = (
                f"the programmer's supply reads {supply_mv / 1000:.2f}V, "
                f"which is neither a 5V nor a 3.3V supply"
            )

        problem = f"The chip's operating VCC is {chip_mv / 1000:g}V, but {supply_text}."
        if command_to_send.get("flags", 0) & FLAG_FORCE or command_to_send.get(
            SUPPLY_OVERRIDE_KEY
        ):
            logger.warning(
                f"{problem} Running it anyway (--force). The wrong supply can "
                f"damage the chip."
            )
            return
        raise SupplyVoltageRefusedError(
            problem,
            chip_mv=chip_mv,
            supply_mv=supply_mv,
        )

    def setup_command(
        self,
        command_to_send: dict,
        config_manager: ConfigManager,
        *,
        allow_outdated_firmware: bool = False,
    ) -> bool:
        """
        Send a setup command on this (already-open) link and validate its ack.

        This is the half of the cold probe (`_probe_port`) that can
        legitimately run again on an already-open link: the setup-command
        send, the ack read (including the spurious-decode-error recovery
        window bounded by `SETUP_ACK_RECOVERY_TIMEOUT_S`), and both the
        firmware-version and hardware-revision gates. Those two gates are
        part of this method BY CONSTRUCTION, never an optional extra a
        future caller can skip -- a caller that reused a link and skipped
        them would be driving firmware whose wire contract it had not
        checked, which is the one genuine security consequence of a reused
        link.

        Returns `False` -- never raises for a merely-failed setup -- when
        the ack is not OK, or (absent the waiver) when the firmware-version
        gate refuses. It does NOT disconnect on a `False` return: whether
        to tear the link down on a failed setup is a caller policy (the
        port walk's "try the next port" for `_probe_port`; a lease's "drop
        the link and cold-connect next time" for a leased setup site), not
        something this shared setup-and-validate code decides for every
        caller. A genuine transport failure during the send/read (a raised
        `SerialError`) propagates unchanged for the same reason.

        A call on a link that is not connected is a caller bug, and this
        method asserts that precondition as its first statement, so the
        failure names this frame
        instead of surfacing later as `send_bytes`'s not-connected
        `SerialError`. The assert raises `AssertionError`, not
        `SerialError`, so inside `_probe_port` it lands in the `except
        Exception` arm, which logs an "Unexpected error while probing"
        line and returns `None` while the port walk continues; `python -O`
        strips it. Both production callers only ever invoke this on a link
        they have just confirmed is open -- `_probe_port` on a
        communicator it just constructed, and a lease's setup site on
        `self.comm` after its own `is_connected()` check -- so neither is
        affected.

        ``allow_outdated_firmware`` waives the two firmware-*version*
        refusals below — the missing-identity refusal and the version floor
        — and NOTHING else. It is an explicit caller opt-in, never inferred
        from the command dict, so a chip operation cannot acquire it by
        accident or by crafting a command. See the block comment at the
        version gate for why the firmware-update read path needs it and why
        no chip operation can ever obtain it.
        """
        assert self.is_connected(), "setup_command requires an open link"
        # Send the user's actual command straight away. MSG_OK_READY
        # carries the firmware identity AND the effective hardware
        # revision, so both gates run off the ack of this command.
        #
        # Validating after the command is on the wire is safe by
        # construction, not by luck. init_programmer_framed does run
        # configure_memory before emitting MSG_OK_READY, but every
        # configure_* handler is pure — it assigns function pointers and
        # pulse defaults, nothing else. The VPP regulator is not engaged
        # until firestarter_operation_init, which blocks on
        # op_wait_for_ack(). Raising below means that ack is never sent, so
        # the operation never starts and the rail stays down.
        self.send_command(command_to_send)
        response = self.expect_ack_response()

        if response.message == GENERIC_FRAME_DECODE_ERROR_TEXT:
            logger.debug(
                f"Port {self.port_name}: setup ack was a spurious "
                f"{GENERIC_FRAME_DECODE_ERROR_TEXT!r} frame — Uno-class "
                f"boards can emit one around a DTR reset. Reading past it "
                f"for up to {SETUP_ACK_RECOVERY_TIMEOUT_S}s for the real ack."
            )
            setup_ack_deadline = time.time() + SETUP_ACK_RECOVERY_TIMEOUT_S
            while response.message == GENERIC_FRAME_DECODE_ERROR_TEXT:
                remaining = setup_ack_deadline - time.time()
                if remaining <= 0:
                    break
                response = self.expect_ack_response(timeout=remaining)

        if response.type == "ERROR" and response.id == MSG_ERR_FRAME_VERSION:
            self._refuse_frame_version(response)

        if response.type == "ERROR" and response.id == MSG_ERR_BAD_FRAME:
            response = self._recover_from_unsupported_frame(
                command_to_send, allow_outdated_firmware
            )

        is_ok, msg = response.type == "OK", response.message
        if not is_ok:
            logger.debug(f"Port {self.port_name} responded but not with OK: {msg}")
            self.setup_refusal = msg
            return False

        # Version gate. The version comes from the identity field of the
        # ack. The [\d.x]+ extraction gives _validate_firmware_version
        # "3.0.0", not the full "3.0.0:uno" identity (the board suffix
        # would make int() choke and reject every board).
        identity = self.firmware_identity
        version_match = re.match(r"[\d.x]+", identity) if identity else None
        #
        # allow_outdated_firmware — the firmware-update read path's waiver.
        #
        # The version gate exists so this host never DRIVES firmware whose
        # wire contract it does not share. Reading the version of firmware
        # in order to replace it is not driving it: the only caller that
        # sets this flag is FirmwareManager.check_current_firmware, whose
        # command is {"state": COMMAND_FW_VERSION} — it engages no bus
        # line and no VPP/VPE rail, reads one text ack and disconnects.
        #
        # Firmware without the identity tail sends a bare 2-byte
        # MSG_OK_READY. Without the waiver, `fw`, `fw --install` and
        # `fw --force` would all stop here, so the one command whose job is
        # to replace that firmware could not run. The version arrives in the
        # next ack as "FW: <version>:<board>", which check_current_firmware
        # parses.
        #
        # The waiver is an explicit caller opt-in, never inferred from the
        # command dict, so a chip operation cannot acquire it by accident
        # or by crafting a command. It does NOT touch the shield-revision
        # gate below, which still refuses (None is a reject there).
        if version_match is None:
            if not allow_outdated_firmware:
                raise FirmwareOutdatedError(
                    "Programmer did not report a firmware version in its "
                    "operation-setup ack. This host requires firmware that "
                    "carries the version and hardware revision in that ack. "
                    "Please upgrade the firmware using 'firestarter fw --install'."
                )
            logger.debug(
                f"{self.port_name}: ack carries no firmware identity; "
                f"proceeding because this is the firmware-update read path."
            )
        elif not allow_outdated_firmware:
            # Refuse firmware with major < 3. FIRESTARTER_DEV_ALLOW_PRE_V12=1
            # skips this refusal, to test the host against v2.x firmware.
            SerialCommunicator._validate_firmware_version(
                version_match.group(0).rstrip("."),
                allow_pre_v12=os.environ.get("FIRESTARTER_DEV_ALLOW_PRE_V12") == "1",
            )
            # A flash4 erase on firmware older than 3.2.2 reaches either a
            # 12 V erase (3.0.0b8-b26) or a "not supported" answer.
            if flash4_erase_gate.needs_newer_firmware(command_to_send, identity):
                raise FirmwareOutdatedError(
                    flash4_erase_gate.firmware_refusal_text(
                        identity.split(":")[0] if identity else None
                    )
                )

        # Shield-revision gate — ordered after the version check because
        # firmware old enough to fail that check cannot be trusted to have
        # reported a revision at all, and before the caller is handed a
        # connection it would immediately start driving.
        SerialCommunicator._validate_hardware_revision(
            command_to_send, self.hw_revision
        )
        SerialCommunicator._validate_supply_vcc(command_to_send, self.supply_vcc_mv)

        self.programmer_info = msg
        logger.debug(f"Programmer setup complete on {self.port_name}: {msg}")
        config_manager.remember_port(self.port_name)  # never promotes a typed --port
        return True

    def _refuse_frame_version(self, response: Response) -> None:
        """Raise FirmwareFrameVersionError for a MSG_ERR_FRAME_VERSION ack.

        The firmware read the binary magic and refused the frame version, so it
        is binary firmware of another frame version, never JSON-era firmware.
        No path resends anything, the firmware-update read path included: a
        JSON query would only draw a MSG_ERR_BAD_FRAME. The parameter is the
        frame version the firmware reads, and it names the side to upgrade.
        """
        firmware = response.params[0] if response.params else 0
        if firmware > cf.VERSION:
            advice = (
                "The firmware is newer than this CLI. Upgrade the CLI: "
                "'pip install --upgrade firestarter'."
            )
        else:
            advice = (
                "The firmware is older than this CLI. Upgrade the firmware "
                "using 'firestarter fw --install'."
            )
        raise FirmwareFrameVersionError(
            f"The firmware on {self.port_name} reads command frame version "
            f"{firmware}, and this CLI sends version {cf.VERSION}. {advice}",
            firmware=firmware,
            host=cf.VERSION,
            port=self.port_name,
        )

    def _recover_from_unsupported_frame(
        self, command_to_send: dict, allow_outdated_firmware: bool
    ) -> Response:
        """Handle MSG_ERR_BAD_FRAME, the firmware's answer to a frame it cannot read.

        Firmware from before the binary command protocol parses every frame
        as JSON, and jsmn rejects the binary magic byte, so it answers every
        binary command with this id. Binary firmware answers a frame version
        it does not read with MSG_ERR_FRAME_VERSION instead, so this id means
        JSON-era firmware (or a frame corrupted past the CRC). A chip
        operation must refuse: this host has no JSON command path.

        The firmware-update read path is the one exception, for the same
        reason it waives the version gate: it reads the version of firmware
        it is about to replace. It resends the version query once, as the
        JSON that firmware understands. No other command is ever sent as JSON.
        """
        is_version_read = (
            command_codec.command_ordinal(command_to_send) == COMMAND_FW_VERSION
        )
        if not (allow_outdated_firmware and is_version_read):
            raise FirmwareOutdatedError(
                f"The firmware on {self.port_name} cannot read this host's "
                f"binary command frames; it predates the binary command "
                f"protocol. Please upgrade the firmware using "
                f"'firestarter fw --install'."
            )
        logger.debug(
            f"{self.port_name}: firmware refused the binary version query; "
            f"resending it as JSON because this is the firmware-update read path."
        )
        self._send_framed(command_codec.encode_legacy_fw_version_query(command_to_send))
        return self.expect_ack_response()

    @staticmethod
    def _probe_port(
        port_name: str,
        baud_rate: int,
        command_to_send: dict,
        config_manager: ConfigManager,
        fault_inject_outgoing: Callable[[bytes], bytes] | None = None,
        allow_outdated_firmware: bool = False,
        refusals: list[str] | None = None,
    ) -> Optional["SerialCommunicator"]:
        """
        Attempts to connect to and validate a programmer on a single port.
        This is a helper for find_and_connect.

        When the setup ack is an ERROR, its text is appended to ``refusals``
        (if given), so the caller can report what the firmware answered.

        ``allow_outdated_firmware`` waives the two firmware-*version* refusals
        below — the missing-identity refusal and the version floor — and
        NOTHING else. See the block comment at the version gate for why the
        firmware-update read path needs it and why no chip operation can ever
        obtain it.
        """
        communicator = None
        try:
            logger.debug(f"Probing for programmer on {port_name}...")
            communicator = SerialCommunicator(port=port_name, baud_rate=baud_rate)
            # Dev-only: arm the outgoing-frame fault BEFORE
            # the first send_command below. Default None => production no-op.
            if fault_inject_outgoing is not None:
                communicator._fault_inject_outgoing = fault_inject_outgoing
            communicator.consume_remaining_input()

            # setup_command carries the send, the ack read (including the
            # spurious-decode-error recovery window), and both validation
            # gates. A falsy result here is a port-walk decision, not a
            # setup decision: this probe disconnects and tries the next
            # candidate port. setup_command itself never disconnects on a
            # falsy result, precisely so a lease's second-and-later setup
            # (which shares this method but is not a port walk) can decide
            # its own policy instead.
            if not communicator.setup_command(
                command_to_send,
                config_manager,
                allow_outdated_firmware=allow_outdated_firmware,
            ):
                refusal = getattr(communicator, "setup_refusal", None)
                if refusals is not None and refusal:
                    refusals.append(refusal)
                communicator.disconnect()
                return None

            logger.debug(
                f"Programmer found on {port_name}: {communicator.programmer_info}"
            )
            return communicator

        except (HardwareRevisionUnsupportedError, SupplyVoltageRefusedError):
            # MUST precede the SerialError clause below (it is a subclass) and
            # MUST re-raise. `return None` would show a safety refusal as
            # "no programmer found" for a board that is attached.
            if communicator:
                communicator.disconnect()
            raise
        except (SerialError, FirmwareOutdatedError) as e:
            logger.debug(f"Probe failed for {port_name}: {e}")
            if communicator:
                communicator.disconnect()
            if isinstance(e, FirmwareOutdatedError):
                raise
        except ProtocolNotImplementedError:
            if communicator:
                communicator.disconnect()
            raise
        except Exception as e:
            logger.error(f"Unexpected error while probing {port_name}: {e}")
            if communicator:
                communicator.disconnect()
        return None

    @classmethod
    def find_and_connect(
        cls,
        command_to_send: dict,
        config_manager: ConfigManager,
        preferred_port: str | None = None,
        baud_rate: int = int(BAUD_RATE),
        fault_inject_outgoing: Callable[[bytes], bytes] | None = None,
        allow_outdated_firmware: bool = False,
        restrict_to_port: bool | None = None,
    ) -> "SerialCommunicator":
        """
        Finds a compatible programmer by probing potential serial ports.

        ``restrict_to_port`` decides whether the resolved port is the ONLY
        candidate. None (the default) infers it from the config's transient
        mark: `cli()` records a typed ``--port`` with persist=False, and every
        command reads the port back out of the in-memory config, so that mark is
        the only surviving evidence that the operator named a port on THIS run
        rather than the app remembering one from a previous successful run. A
        typed port is a command and is obeyed exactly; a remembered one yields
        to discovery, or replugging a board would strand every later invocation.
        The inference tests `is True` rather than truthiness so a config double
        answering every call with a Mock falls to the permissive branch instead
        of silently acquiring a restriction.

        ``allow_outdated_firmware`` is forwarded verbatim to ``_probe_port``
        and waives ONLY the firmware-version refusals there. It defaults to
        False, so every caller that does not explicitly ask for it keeps the
        strict gate; the single production caller that asks is
        ``FirmwareManager.check_current_firmware``.

        ``fault_inject_outgoing`` (dev-only) installs an
        outgoing-frame mutation hook on each probed communicator BEFORE the first
        ``send_command`` (the setup/handshake command). It defaults to None, so
        the production path is byte-identical. It exists because a READ's
        MAIN phase emits only plaintext acks (``send_string``) — the setup command
        sent here is the ONLY corruptible host→fw command frame, so the outgoing
        fault MUST be injected at connection time, not after setup.
        """
        # Encode once before any port is opened, so a dict the command frame
        # cannot carry raises CommandEncodeError here instead of failing every
        # probe and surfacing as "no programmer found".
        command_codec.encode_command(command_to_send)

        # Was the port named on THIS invocation, or merely remembered from a
        # previous successful run? `cli()` records a typed --port with
        # persist=False, and every command reads it back out of the in-memory
        # config, so the transient mark is the only surviving evidence of which
        # one it was. The test is `is True`, not truthiness: a
        # config double that answers every call with a Mock must fall to the
        # permissive branch, not silently acquire a restriction.
        if restrict_to_port is None:
            restrict_to_port = config_manager.is_transient("port") is True
        port_named_this_run = restrict_to_port
        if not preferred_port:
            preferred_port = config_manager.get_value("port")

        potential_ports = cls._list_potential_ports(
            preferred_port, restrict_to_preferred=port_named_this_run
        )
        if not potential_ports:
            raise ProgrammerNotFoundError("No potential serial ports found.")

        # For non-verbose mode, provide a single-line status update via the logger.
        # Our custom handler will interpret the 'status' extra to handle overwriting.
        status_update_active = False
        if logger.isEnabledFor(logging.INFO) and not logger.isEnabledFor(logging.DEBUG):
            logger.info("Connecting...", extra={"status": "start"})
            status_update_active = True

        refusals: list[str] = []
        for port_name in potential_ports:
            try:
                with transport_counters.probe_scope():
                    communicator = cls._probe_port(
                        port_name,
                        baud_rate,
                        command_to_send,
                        config_manager,
                        fault_inject_outgoing=fault_inject_outgoing,
                        allow_outdated_firmware=allow_outdated_firmware,
                        refusals=refusals,
                    )
                if communicator:
                    if status_update_active:
                        logger.info("Connecting... OK      ", extra={"status": "end"})
                    # The "Programmer found on..." message is logged by _probe_port on a new line.
                    return communicator
            except (
                FirmwareOutdatedError,
                HardwareRevisionUnsupportedError,
                SupplyVoltageRefusedError,
                ProtocolNotImplementedError,
            ) as e:
                if status_update_active:
                    logger.info("Connecting... Failed  ", extra={"status": "end"})
                # If firmware is outdated, the shield revision cannot safely
                # drive this chip, or the protocol is not implemented, stop
                # probing and raise the specific error (all three are
                # stop-probing, surface-the-specific-error cases). Listing the
                # revision error here is about closing the "Connecting..."
                # status line — it already escapes the loop by not matching any
                # clause, but it would leave that line dangling on the way out.
                raise e

        # If the loop completes without finding a programmer, it's a failure.
        if status_update_active:
            logger.info("Connecting... Failed  ", extra={"status": "end"})
        answered = f" It answered '{refusals[-1]}'." if refusals else ""
        if preferred_port and port_named_this_run:
            # Port was named, so the search was restricted to it. Say which port
            # failed and name the causes that are left: firmware too old for
            # the binary command frame raised FirmwareOutdatedError before
            # this point. A board that does not answer can still be
            # reflashed, because avrdude talks to the bootloader and not to
            # the firmware.
            raise ProgrammerNotFoundError(
                f"No compatible programmer answered on {preferred_port}."
                f"{answered} If a board is attached there, the firmware may "
                "have refused the command parameters, or the board may have "
                "no Firestarter firmware. The board can still be flashed "
                "directly: "
                f"firestarter --port {preferred_port} fw --install"
            )
        if refusals:
            raise ProgrammerNotFoundError(
                "No compatible programmer found on any port. A board answered "
                f"'{refusals[-1]}'. The firmware may have refused the command "
                "parameters."
            )
        raise ProgrammerNotFoundError("No compatible programmer found on any port.")


class FaultInjectingSerialCommunicator(SerialCommunicator):
    """Dev-only subclass for fw→host fault injection.

    NOT imported in production code. Used only within the dev fault-inject
    subcommand scope. Overrides _decode_id_frame to corrupt the body bytes
    before codec decode — exercising the host decoder's resync path (bounded-
    desync + fail-fast).

    Only _decode_id_frame is overridden, so the body of
    _read_and_parse_lines() is the production one.
    """

    def __init__(
        self,
        *args: Any,
        corrupt_incoming_once: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._corrupt_incoming_once = corrupt_incoming_once
        self._fault_fired = False

    def _decode_id_frame(self, frame_len: int, body: bytes) -> LogMessage | None:
        """One-shot incoming-frame fault injection: flip last body byte exactly once.

        After the first call, _fault_fired is set and subsequent calls pass
        through unmodified (one-shot guard). This causes codec.decode_id_frame's
        CRC8 check to fail on the first call, which surfaces as None →
        _read_and_parse_lines re-syncs without touching its body.
        """
        if self._corrupt_incoming_once and not self._fault_fired:
            self._fault_fired = True
            # Flip last byte (CRC8 position) before decode — causes CRC8 mismatch.
            body = body[:-1] + bytes([body[-1] ^ 0x01])
        return super()._decode_id_frame(frame_len, body)
