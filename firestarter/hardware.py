"""
Project Name: Firestarter
Copyright (c) 2025 Henrik Olsson

Permission is hereby granted under MIT license.
Hardware Management Module
"""

import logging
import time
from collections.abc import Callable
from typing import NamedTuple, TypedDict

from firestarter.channel import PY32_BOARDS
from firestarter.codec import volts
from firestarter.config import ConfigManager
from firestarter.constants import (
    BANDGAP_ADC_FULL_SCALE,
    COMMAND_CONFIG,
    COMMAND_DEV_ADC,
    COMMAND_HW_VERSION,
    COMMAND_READ_VPE,
    COMMAND_READ_VPP,
    CONFIG_BANDGAP_MAX_MV,
    CONFIG_BANDGAP_MIN_MV,
    CONFIG_R1_MAX,
    CONFIG_R1_MIN,
    CONFIG_R2_MAX,
    CONFIG_R2_MIN,
    FIXED_VREFINT_MV,
)
from firestarter.exceptions import (
    HardwareOperationError,
    ProtocolNotImplementedError,
    SerialError,
)
from firestarter.frame_parser import Response
from firestarter.messages import (
    CATALOG,
    MSG_DATA_ADC_RAW,
    MSG_DATA_VPE_MV,
    MSG_DATA_VPP_MV,
    MSG_OK_CFG,
    MSG_WARN_VCC_IMPLAUSIBLE,
)
from firestarter.serial_comm import SerialCommunicator

logger = logging.getLogger("Hardware")

# Revision codes the firmware accepts in a config command; -1 is the CLI's
# spelling of 0xFF, "no override".
_CONFIG_REVISIONS = frozenset({-1, 0, 1, 2, 3, 4, 5, 0xFF})


class Calibration(TypedDict):
    """The stored calibration that MSG_OK_CFG reports."""

    r1: int
    r2: int
    bandgap_mv: int
    # 0 on PY32 boards without AVR-style bandgap calibration.
    bandgap_adc: int


def bandgap_from_measured_vcc(vcc_mv: int, bandgap_adc: int) -> int | None:
    """Back-solve this MCU's bandgap from a meter reading of the supply pin.

    The ADC is ratiometric: bandgap_adc = Vbg / VCC * 1024, so
    Vbg = VCC_meter * bandgap_adc / 1024, rounded to the nearest mV. One meter
    reading on the supply pin is the whole measurement.

    Returns None for a result outside 1000-1200 mV (the ATmega datasheet
    window), or for a count of 0 or above full scale. The firmware trusts a
    stored bandgap to judge programming voltages, so an implausible one is
    refused, never clamped.
    """
    if vcc_mv <= 0 or not 0 < bandgap_adc <= BANDGAP_ADC_FULL_SCALE:
        return None
    bandgap_mv = (vcc_mv * bandgap_adc + BANDGAP_ADC_FULL_SCALE // 2) // (
        BANDGAP_ADC_FULL_SCALE
    )
    if not CONFIG_BANDGAP_MIN_MV <= bandgap_mv <= CONFIG_BANDGAP_MAX_MV:
        return None
    return bandgap_mv


def _config_value_refusal(
    rev: int | None, r1_val: int | None, r2_val: int | None
) -> str | None:
    """The reason a config value is out of the firmware's band, or None."""
    if rev is not None and rev not in _CONFIG_REVISIONS:
        return f"the revision code {rev} is not 0-5 or -1."
    if r1_val is not None and not CONFIG_R1_MIN <= r1_val <= CONFIG_R1_MAX:
        return f"R1 {r1_val} is outside {CONFIG_R1_MIN}-{CONFIG_R1_MAX} ohm."
    if r2_val is not None and not CONFIG_R2_MIN <= r2_val <= CONFIG_R2_MAX:
        return f"R2 {r2_val} is outside {CONFIG_R2_MIN}-{CONFIG_R2_MAX} ohm."
    return None


# Plausible internal-VCC band, in millivolts. USB VBUS is specified
# 4.75-5.25 V (USB 2.0 section 7.2.2) and the board derives VCC from it
# through a series switch, so a reading outside this band is the stored
# bandgap or supply needing investigation. A bad reference scales every VPP/VPE
# reading. The band applies to every board: the 5 V Uno boards, and the
# MicroPetal Uno with its VCC jumper at 5 V.
VCC_PLAUSIBLE_MIN_MV = 4400
VCC_PLAUSIBLE_MAX_MV = 5250
# The MicroPetal Uno can also supply 3.3 V (its VCC jumper at 3.3 V). This is
# 3.3 V +/-10 %, which takes in the tolerance of its fixed internal reference.
VCC_3V3_PLAUSIBLE_MIN_MV = 2970
VCC_3V3_PLAUSIBLE_MAX_MV = 3630


def _identity_board(firmware_identity: str | None) -> str:
    """The board name from a "<version>:<board>" firmware identity."""
    return (firmware_identity or "").rsplit(":", 1)[-1]


def _warn_if_vcc_implausible(vcc_mv: int, firmware_identity: str | None = None) -> bool:
    """Log a warning when `vcc_mv` is outside the band. Returns True when it
    warned, so the caller warns once a command.

    A PY32 board has no bandgap calibration: it reads VCC against VREFINT at
    a fixed value, and `firestarter cal` refuses it. Its text tells the
    operator what to check, and does not point at a calibration.
    """
    if VCC_PLAUSIBLE_MIN_MV <= vcc_mv <= VCC_PLAUSIBLE_MAX_MV:
        return False
    if _identity_board(firmware_identity) in PY32_BOARDS:
        if VCC_3V3_PLAUSIBLE_MIN_MV <= vcc_mv <= VCC_3V3_PLAUSIBLE_MAX_MV:
            return False
        logger.warning(
            f"Internal VCC reads {vcc_mv} mV, outside "
            f"{VCC_PLAUSIBLE_MIN_MV}-{VCC_PLAUSIBLE_MAX_MV} mV (5 V) and "
            f"{VCC_3V3_PLAUSIBLE_MIN_MV}-{VCC_3V3_PLAUSIBLE_MAX_MV} mV (3.3 V). "
            f"This board reads VCC against its fixed internal reference "
            f"({FIXED_VREFINT_MV} mV), which has a tolerance. Check the 5 V or "
            "3.3 V supply and the VCC jumper. This board has no calibration."
        )
        return True
    logger.warning(CATALOG[MSG_WARN_VCC_IMPLAUSIBLE].format % vcc_mv)
    return True


class ProgrammerIdentity(NamedTuple):
    """The two identity values the `MSG_OK_READY` ack carries: the
    human hardware-revision bucket string (ACK #2, `CMD_HW_VERSION`) and the
    raw `"<version>:<board>"` firmware/board tail (ACK #1, set on
    `comm.firmware_identity` during the setup-ack decode). Fields are named
    so callers read them by name -- two `Optional[str]` positionals
    type-check clean when swapped, and a name makes that impossible."""

    hw_revision: str | None
    fw_board_identity: str | None


def _scrub_identity(raw: str | None) -> str | None:
    """Scrub a raw firmware/board identity string for safe recording and
    rendering.

    Keeps only printable ASCII (0x20-0x7E inclusive, so ':', '.', digits and
    letters all survive) and replaces every other character -- U+FFFD from
    serial_comm.py's errors="replace" decode, '\\n', '\\r', any control byte
    -- with a single "?". A partially mangled identity survives with "?" in
    place of the bad bytes and therefore stays visibly faulty: a
    mangled identity is evidence of a transport fault, never silently
    converted to unknown. Truncates to a defensive maximum of 64 characters
    (the firmware caps its tail at 32 in firestarter.cpp, so this is slack,
    not a functional limit). An identity with no printable content at all
    collapses to None because there is no evidence to preserve and a blank
    rendering is not allowed.
    """
    if raw is None or raw == "":
        return None
    scrubbed = "".join(c if "\x20" <= c <= "\x7e" else "?" for c in raw)
    scrubbed = scrubbed[:64]
    return scrubbed if scrubbed else None


def _command(state: int, flags: int = 0, **fields: int) -> dict[str, int]:
    """A command dict: the state, any fields, and the flags only when set."""
    command = {"state": state, **fields}
    if flags:
        command["flags"] = flags
    return command


class HardwareManager:
    """
    Manages interactions with the EPROM programmer hardware for non-EPROM
    specific operations. This includes retrieving hardware revision, setting
    hardware configurations (like resistor values for voltage dividers),
    and reading VPP/VPE voltages.
    """

    # The firmware's error id from the last read_adc_raw() call, or None.
    # MSG_ERR_UNKNOWN_CMD means the image does not have CMD_DEV_ADC.
    last_adc_error_code: int | None = None

    def __init__(self, config_manager: ConfigManager):
        self.config = config_manager
        # The error that ended the last command that returned False, or
        # None. `firestarter.api` raises it instead of reading the log.
        self.last_error: Exception | None = None

    def _execute_simple_command(
        self, command_dict: dict, operation_name: str
    ) -> tuple[bool, str | None]:
        """
        Connects, sends a command, expects an OK, and disconnects.
        Returns (success_status, message_from_programmer).
        """
        comm = None
        self.last_error = None
        try:
            comm = SerialCommunicator.find_and_connect(command_dict, self.config)
            # find_and_connect sends command_dict and expects an OK; the
            # message part of that OK is the response.
            if comm.programmer_info is not None:
                logger.info(f"{operation_name}: {comm.programmer_info}")
                return True, comm.programmer_info
            else:
                # This case should ideally be caught by find_and_connect if expect_ack fails.
                logger.error(f"Failed to {operation_name.lower()}. No valid response.")
                self.last_error = HardwareOperationError(
                    f"{operation_name}: no valid response"
                )
                return False, None
        except SerialError as e:
            logger.error(f"{operation_name} failed: {e}")
            self.last_error = e
            return False, None
        finally:
            if comm:
                comm.disconnect()

    def get_hardware_revision(self, flags: int = 0) -> bool:
        """
        Reads the hardware revision of the programmer.
        Returns True if successful, False otherwise.
        """
        logger.info("Reading hardware revision...")
        return self._query_ack(_command(COMMAND_HW_VERSION, flags), "Hardware revision")

    def _query_ack(self, command: dict, label: str) -> bool:
        """Connect, log the data ack that follows the setup ack, disconnect.

        find_and_connect consumes the first OK. The second response carries
        the data. Logs "<Label>: <msg>" or "Failed to read <label>: <msg>".
        """
        comm = None
        self.last_error = None
        try:
            comm = SerialCommunicator.find_and_connect(command, self.config)
            is_ok, msg = comm.expect_ack()
            if is_ok:
                logger.info(f"{label}: {msg}")
                return True
            logger.error(f"Failed to read {label.lower()}: {msg}")
            self.last_error = HardwareOperationError(f"{label}: {msg}")
            return False
        except SerialError as e:
            logger.error(f"Failed to read {label.lower()}: {e}")
            self.last_error = e
            return False
        finally:
            if comm:
                comm.disconnect()

    def read_programmer_identity(self, flags: int = 0) -> ProgrammerIdentity:
        """Value-returning sibling of get_hardware_revision: returns both
        identity values the setup ack carries -- the coarse
        revision-bucket string (or None on any transport error / a
        non-ready ack) and the raw firmware/board identity tail -- instead
        of only logging the former.

        Mirrors get_hardware_revision's exact find_and_connect -> expect_ack
        -> disconnect handshake but returns data rather than printing (same
        relationship sample_vpp_mv/_sample_one_voltage bears to
        read_vpp_voltage). This is the auto-capture source for both
        AutoCapture.hw_revision and AutoCapture.fw_board_identity -- a coarse
        bucket or an honest None is an accepted outcome
        for either field, never a fabricated value. Opens ONE serial read
        (energize/query only) -- no VPP-set, no wire-dict, no --force.
        get_hardware_revision keeps its bool contract: the `dev hw` CLI
        command depends on it.

        `comm.firmware_identity` is read before `comm.expect_ack()`:
        it is populated by the setup ack that already happened inside
        find_and_connect, and reading it early means the ack-failure branch
        can still return it -- the two values fail independently. A board
        built without HARDWARE_REVISION answers MSG_ERR_UNKNOWN_CMD here and
        is exactly the board a triager most needs to identify.
        """
        try:
            return self.identify_programmer(flags)
        except SerialError as e:
            logger.error(f"Failed to read hardware revision: {e}")
            return ProgrammerIdentity(
                hw_revision=None,
                fw_board_identity=getattr(e, "fw_board_identity", None),
            )

    def identify_programmer(self, flags: int = 0) -> ProgrammerIdentity:
        """`read_programmer_identity` that raises in place of logging.

        A transport failure, no Firestarter firmware on the port
        (`ProgrammerNotFoundError`), or a firmware version this host cannot
        drive (`FirmwareOutdatedError`, `FirmwareFrameVersionError`) is raised.
        A firmware that answers the setup but not the revision query returns
        `hw_revision=None` with its identity. `firestarter.api` uses this.
        """
        command = _command(COMMAND_HW_VERSION, flags)
        comm = None
        fw_board_identity = None
        try:
            comm = SerialCommunicator.find_and_connect(command, self.config)
            fw_board_identity = _scrub_identity(comm.firmware_identity)
            is_ok, msg = comm.expect_ack()
            if is_ok:
                return ProgrammerIdentity(
                    hw_revision=msg, fw_board_identity=fw_board_identity
                )
            logger.error(f"Failed to read hardware revision: {msg}")
            return ProgrammerIdentity(
                hw_revision=None, fw_board_identity=fw_board_identity
            )
        except SerialError as e:
            # The identity of a firmware that answered the setup survives a
            # later failure, for read_programmer_identity.
            e.fw_board_identity = fw_board_identity  # type: ignore[attr-defined]
            raise
        finally:
            if comm:
                comm.disconnect()

    def set_hardware_config(
        self,
        rev: int | None = None,
        r1_val: int | None = None,
        r2_val: int | None = None,
        flags: int = 0,
    ) -> bool:
        """
        Sets hardware configuration parameters on the programmer.
        Returns True if successful, False otherwise.

        A value the firmware refuses is refused here, before the port opens.
        The firmware reads a leading '-' as 0 and truncates rev to 8 bits
        before its own check, so the raw value is checked here.
        """
        refusal = _config_value_refusal(rev, r1_val, r2_val)
        if refusal:
            logger.error(f"Hardware configuration refused: {refusal}")
            self.last_error = HardwareOperationError(
                f"Hardware configuration refused: {refusal}"
            )
            return False
        command = _command(COMMAND_CONFIG, flags)
        log_parts = []
        if rev is not None:
            if rev == -1:  # Special value to disable override
                logger.info("Disabling hardware revision override.")
                command["rev"] = 0xFF
            else:
                command["rev"] = rev
            log_parts.append(f"RevOverride={command['rev']}")
        if r1_val is not None:
            command["r1"] = r1_val
            log_parts.append(f"R1(VPE)={r1_val}")
        if r2_val is not None:
            command["r2"] = r2_val
            log_parts.append(f"R2(GND)={r2_val}")

        if not log_parts:
            logger.info("Reading current hardware configuration...")
        else:
            logger.info(f"Setting hardware configuration: {', '.join(log_parts)}")

        if not log_parts:
            return self._query_ack(command, "Hardware configuration")
        success, _ = self._execute_simple_command(command, "Hardware configuration")
        return success

    def read_calibration(self, flags: int = 0) -> Calibration | None:
        """Read r1, r2, the calibrated bandgap and the raw bandgap count.

        `bandgap_adc` is the count that `bandgap_from_measured_vcc` needs. It
        is 0 on a board that takes no calibration (the PY32F071 boards). The revision
        override is not returned: `read_hardware_config` returns it.

        Returns None on any transport error, or when the reply is not a
        MSG_OK_CFG.
        """
        value = self.read_hardware_config(flags)
        if value is None:
            return None
        return Calibration(
            r1=value["r1"],
            r2=value["r2"],
            bandgap_mv=value["bandgap_mv"],
            bandgap_adc=value["bandgap_adc"],
        )

    def read_hardware_config(self, flags: int = 0) -> dict[str, int] | None:
        """Read the stored configuration: r1, r2, the revision override, the
        calibrated bandgap and the raw bandgap count.

        `override` is the revision code (0-5), or 0xFF when no override is set.
        Returns None on any transport error, or when the reply is not a
        MSG_OK_CFG.
        """
        command = _command(COMMAND_CONFIG, flags)
        comm = None
        self.last_error = None
        try:
            comm = SerialCommunicator.find_and_connect(command, self.config)
            response = comm.expect_ack_response()
            if response.type != "OK" or response.id != MSG_OK_CFG:
                self.last_error = HardwareOperationError(
                    f"The programmer did not report its configuration: {response.message}"
                )
                return None
            r1, r2, override, bandgap_mv, bandgap_adc = response.params
            return {
                "r1": r1,
                "r2": r2,
                "override": override,
                "bandgap_mv": bandgap_mv,
                "bandgap_adc": bandgap_adc,
            }
        except SerialError as e:
            logger.debug(f"Failed to read the hardware configuration: {e}")
            self.last_error = e
            return None
        finally:
            if comm:
                comm.disconnect()

    def set_bandgap_mv(self, bandgap_mv: int, flags: int = 0) -> bool:
        """Store the bandgap: a calibration from bandgap_from_measured_vcc,
        or the nominal for --reset.

        A value outside the firmware's accepted band is refused here, before
        the port opens: the firmware refuses it too.
        """
        if not CONFIG_BANDGAP_MIN_MV <= bandgap_mv <= CONFIG_BANDGAP_MAX_MV:
            text = (
                f"Calibration refused: the bandgap {bandgap_mv} mV is "
                f"outside {CONFIG_BANDGAP_MIN_MV}-{CONFIG_BANDGAP_MAX_MV} mV."
            )
            logger.error(text)
            self.last_error = HardwareOperationError(text)
            return False
        command = _command(COMMAND_CONFIG, flags, bg=bandgap_mv)
        success, _ = self._execute_simple_command(command, "Calibration")
        return success

    def _read_voltage_loop(
        self,
        state_to_set: int,
        voltage_type_str: str,
        timeout_seconds: float | None = None,
        flags: int = 0,
        on_sample: Callable[[int, int], None] | None = None,
        cancel: Callable[[], bool] | None = None,
    ) -> bool:
        """
        Continuously reads and prints voltage from the programmer.

        `on_sample(rail_mv, vcc_mv)` (firestarter.api) gets each reading in
        place of the printed line; nothing is printed then. `cancel()` is
        asked after each reading; when it returns True the reading stops
        as at a timeout. A failure is kept in `last_error`.
        """
        self.last_error = None
        if on_sample is None:
            show: Callable[..., None] = print
        else:

            def show(*_args: object, **_kwargs: object) -> None:
                pass

        logger.info(f"Reading {voltage_type_str} voltage...")
        if timeout_seconds:
            logger.info(f"Reading will stop after {timeout_seconds} seconds.")
        elif on_sample is None:
            logger.info("Reading continuously. Press Ctrl+C to stop.")

        command_for_connect = _command(state_to_set, flags)
        comm = None
        # True while the firmware runs the monitor and has not got DONE.
        # The firmware turns on the rail before READY and accepts DONE
        # before the start ACK, so this flag is set when the command is sent.
        monitor_active = False

        def stop_monitor(fail_level: int = logging.ERROR) -> bool:
            """Send DONE one time. Keep its failure apart from read failures."""
            nonlocal monitor_active
            monitor_active = False
            assert comm is not None
            try:
                comm.send_done()
            except SerialError as e:
                logger.log(
                    fail_level, f"Failed to stop {voltage_type_str} reading: {e}"
                )
                return False
            except KeyboardInterrupt:
                logger.log(
                    fail_level,
                    f"Failed to stop {voltage_type_str} reading: "
                    "interrupted while sending DONE",
                )
                return False
            return True

        try:
            comm = SerialCommunicator.find_and_connect(command_for_connect, self.config)
            monitor_active = True

            # Wait for the firmware to signal it's ready before we start the reading loop.
            # This establishes a handshake and prevents a race condition.
            try:
                is_ok, msg = comm.expect_ack()
            except ProtocolNotImplementedError:
                monitor_active = False  # an ERROR frame: send no DONE
                raise
            if not is_ok:
                # An ERROR ends the command on the firmware: send no DONE.
                monitor_active = False
                logger.error(
                    f"Firmware did not signal ready for voltage reading: {msg}"
                )
                self.last_error = HardwareOperationError(
                    f"Firmware did not signal ready for voltage reading: {msg}"
                )
                return False
            logger.debug(f"Firmware ready for voltage reading: {msg}")

            # After receiving ready, send an ACK to start the reading loop on the firmware.
            comm.send_ack()

            # The VCC warning is printed once per command, not once per
            # reading: the condition cannot change between samples.
            vcc_warned = False
            start_time = time.time()
            while True:
                response = comm.get_response()
                response_type = response.type
                message = response.message

                if response_type == "DATA":
                    reading = self._parse_voltage_frame(response)
                    if reading is not None:
                        rail_mv, vcc_mv = reading
                        if not vcc_warned and _warn_if_vcc_implausible(
                            vcc_mv, comm.firmware_identity
                        ):
                            vcc_warned = True
                        message = (
                            f"{voltage_type_str}: {volts(rail_mv)}, "
                            f"Internal VCC: {volts(vcc_mv)}"
                        )
                        if on_sample is not None:
                            on_sample(rail_mv, vcc_mv)
                    show(f"\r{message}    ", end="", flush=True)

                    if timeout_seconds and (time.time() - start_time > timeout_seconds):
                        show()  # Newline after continuous printing
                        stopped = stop_monitor()
                        logger.info(
                            f"{voltage_type_str} reading timed out after {timeout_seconds}s."
                        )
                        return stopped
                    if cancel is not None and cancel():
                        stopped = stop_monitor()
                        logger.info(f"{voltage_type_str} reading stopped.")
                        return stopped

                    comm.send_ack()  # Acknowledge data and request next reading
                elif response_type == "OK":
                    monitor_active = False
                    show()
                    logger.info(
                        f"{voltage_type_str} reading finished by programmer: {message or 'OK'}"
                    )
                    return True
                elif response_type == "WARN":
                    # A warning never ends a read, and it is not a sample:
                    # do NOT ack here -- the reading it precedes is still
                    # coming. No log call: _log_response in serial_comm
                    # already surfaces every WARN frame at logging.WARNING.
                    show()
                elif response_type == "ERROR":
                    monitor_active = False
                    show()
                    logger.error(f"Error reading {voltage_type_str}: {message}")
                    self.last_error = HardwareOperationError(
                        f"Error reading {voltage_type_str}: {message}"
                    )
                    return False
                else:  # Timeout or unexpected
                    show()
                    logger.error(
                        f"Unexpected response or timeout reading {voltage_type_str}: {response_type} - {message}"
                    )
                    self.last_error = HardwareOperationError(
                        f"Unexpected response or timeout reading "
                        f"{voltage_type_str}: {response_type} - {message}"
                    )
                    return False
        except (SerialError, HardwareOperationError) as e:
            show()
            logger.error(f"Failed to read {voltage_type_str} voltage: {e}")
            self.last_error = e
            return False
        except KeyboardInterrupt:
            show()  # Newline after Ctrl+C
            if monitor_active and not stop_monitor():
                return False
            logger.info(f"\n{voltage_type_str} reading stopped by user.")
            return True
        finally:
            # Unexpected frames, parse errors and transport errors must also
            # release the monitor rail. The first error is already logged,
            # so a DONE failure here is logged at debug level only.
            if comm:
                try:
                    if monitor_active:
                        stop_monitor(logging.DEBUG)
                    comm.disconnect()
                except KeyboardInterrupt:
                    logger.debug(
                        f"Cleanup after {voltage_type_str} reading interrupted."
                    )

    def read_vpp_voltage(
        self, timeout_seconds: int | None = None, flags: int = 0
    ) -> bool:
        """Reads the VPP voltage from the programmer."""
        return self._read_voltage_loop(COMMAND_READ_VPP, "VPP", timeout_seconds, flags)

    def read_vpe_voltage(
        self, timeout_seconds: int | None = None, flags: int = 0
    ) -> bool:
        """Reads the VPE voltage from the programmer."""
        return self._read_voltage_loop(COMMAND_READ_VPE, "VPE", timeout_seconds, flags)

    def monitor_voltage(
        self,
        rail: str,
        on_sample: Callable[[int, int], None],
        cancel: Callable[[], bool] | None = None,
        timeout_seconds: float | None = None,
        flags: int = 0,
    ) -> bool:
        """Read the "VPP" or "VPE" rail until `cancel()` returns True, the
        timeout ends, or the firmware ends the reading. Each reading goes to
        `on_sample(rail_mv, vcc_mv)`; nothing is printed. Returns False on a
        failure, with the error in `last_error`."""
        state = {"VPP": COMMAND_READ_VPP, "VPE": COMMAND_READ_VPE}[rail]
        return self._read_voltage_loop(
            state, rail, timeout_seconds, flags, on_sample=on_sample, cancel=cancel
        )

    def _parse_voltage_frame(self, response: Response) -> tuple[int, int] | None:
        """
        Returns `(rail_mv, vcc_mv)` from a MSG_DATA_VPP_MV / MSG_DATA_VPE_MV
        frame.

        Returns None (honest fallback, never a fabricated 0) for any other
        response, e.g. a text line or another message id.
        """
        if response.id not in (MSG_DATA_VPP_MV, MSG_DATA_VPE_MV):
            return None
        rail_mv, vcc_mv = response.params
        return rail_mv, vcc_mv

    def _sample_one_voltage(self, state: int, n: int = 3, flags: int = 0) -> int | None:
        """
        Reads N DATA frames for the given rail `state` (COMMAND_READ_VPP or
        COMMAND_READ_VPE) and returns the median reconstructed mV value.

        Mirrors the _read_voltage_loop handshake (find_and_connect ->
        expect_ack -> send_ack -> get_response) but stops after `n` frames
        instead of looping forever, and returns a value instead of printing.

        Unlike the standalone read loop (which runs until the OPERATOR hits
        Ctrl+C), this method stops acking after `n` frames.
        The firmware's hw_read_voltage handler recognizes an explicit
        `DONE` message (mirrors eprom_write's OP_MSG_DONE handling) and ends
        the command immediately on receipt, so we send one here -- before
        disconnecting -- instead of leaving the command active until the
        firmware's watchdog ends it.

        Returns None on any transport error, a non-ready ack, a non-DATA
        response, or when no sample could be parsed (honest fallback, never
        a fabricated 0).
        """
        command_for_connect = _command(state, flags)
        comm = None
        samples: list = []
        try:
            comm = SerialCommunicator.find_and_connect(command_for_connect, self.config)

            is_ok, _ = comm.expect_ack()
            if not is_ok:
                return None

            comm.send_ack()  # start the reading loop on the firmware
            vcc_warned = False

            for _ in range(n):
                response = comm.get_response()
                if response.type == "WARN":
                    # Same contract as _read_voltage_loop: a warning precedes
                    # the DATA frame for its own sample and must not consume
                    # this iteration's ack. serial_comm already logged it.
                    response = comm.get_response()
                if response.type != "DATA":
                    break
                reading = self._parse_voltage_frame(response)
                if reading is not None:
                    rail_mv, vcc_mv = reading
                    samples.append(rail_mv)
                    if not vcc_warned and _warn_if_vcc_implausible(
                        vcc_mv, comm.firmware_identity
                    ):
                        vcc_warned = True
                comm.send_ack()  # acknowledge data and request next reading

            # Tell the firmware to end the command now, rather than letting
            # it stay active until its own watchdog times it out.
            comm.send_done()
        except (SerialError, HardwareOperationError) as e:
            logger.debug(f"Failed to sample voltage: {e}")
            return None
        finally:
            if comm:
                comm.disconnect()

        import statistics

        return int(statistics.median(samples)) if samples else None

    def read_adc_raw(self, flags: int = 0) -> list[dict[str, int]] | None:
        """Read the raw ADC diagnostic frames (dev-gated CMD_DEV_ADC).

        The firmware sweeps three rail states in one command and emits one
        MSG_DATA_ADC_RAW frame per state, so all three are sampled at a single
        pot setting. Every field is a full integer, unlike the vpp/vpe
        monitors whose wire format carries only tenths of a volt.

        Returns one dict per frame with keys mode, divider_adc, bandgap_adc,
        voltage_mv, vcc_mv, r1, r2 -- or None on any transport error or if no
        frame could be parsed. Never a fabricated zero. When the firmware
        answers with an ERROR frame, `last_adc_error_code` holds its id.
        """
        self.last_adc_error_code = None
        comm = None
        frames: list[dict[str, int]] = []
        command = _command(COMMAND_DEV_ADC, flags)
        try:
            # No expect_ack() here. find_and_connect consumes the firmware's
            # MSG_OK_READY as part of the handshake, and dt_read_adc sends no
            # second ack -- it emits its three DATA frames and ends. An
            # expect_ack() at this point eats those frames looking for an OK
            # that never comes, then times out.
            comm = SerialCommunicator.find_and_connect(command, self.config)
            for _ in range(3):
                response = comm.get_response()
                if response.type == "ERROR":
                    self.last_adc_error_code = response.id
                if response.type != "DATA":
                    break
                if response.id != MSG_DATA_ADC_RAW:
                    continue
                mode, divider, bandgap, voltage_mv, vcc_mv, r1, r2 = response.params
                frames.append(
                    {
                        "mode": mode,
                        "divider_adc": divider,
                        "bandgap_adc": bandgap,
                        "voltage_mv": voltage_mv,
                        "vcc_mv": vcc_mv,
                        "r1": r1,
                        "r2": r2,
                    }
                )
        except (SerialError, HardwareOperationError) as e:
            logger.debug(f"Failed to read raw ADC: {e}")
            return None
        finally:
            if comm:
                comm.disconnect()
        return frames or None

    def sample_vpp_mv(self, n: int = 3) -> int | None:
        """Value-returning sibling of read_vpp_voltage: median VPP mV over
        `n` samples (100 mV resolution), or None if not measured."""
        return self._sample_one_voltage(COMMAND_READ_VPP, n=n)

    def sample_vpe_mv(self, n: int = 3) -> int | None:
        """Value-returning sibling of read_vpe_voltage: median VPE mV over
        `n` samples (100 mV resolution), or None if not measured."""
        return self._sample_one_voltage(COMMAND_READ_VPE, n=n)
