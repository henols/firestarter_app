"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Consolidated application exception hierarchy for the Firestarter host CLI.
AvrdudeNotFoundError and AvrdudeConfigNotFoundError stay in avr_tool.py
(different domain — avrdude binary discovery).
"""

from typing import Any


class SerialError(Exception):
    """Custom exception for serial communication errors."""

    pass


class SerialTimeoutError(SerialError):
    """Custom exception for serial timeouts."""

    pass


class ProgrammerNotFoundError(SerialError):
    """Custom exception when no programmer is found."""

    pass


class FirmwareOutdatedError(SerialError):
    """Custom exception for outdated firmware."""

    pass


class FirmwareFrameVersionError(FirmwareOutdatedError):
    """The firmware reads another binary command frame version than this host.

    The firmware sent MSG_ERR_FRAME_VERSION with the frame version it reads.
    Either side can be the older one, so the message names which to upgrade.
    A FirmwareOutdatedError subclass so every path that surfaces a version
    refusal to the operator, instead of reporting "no programmer found",
    surfaces this one too.
    """

    def __init__(
        self, *args: object, firmware: int, host: int, port: str | None = None
    ) -> None:
        super().__init__(*args)
        self.firmware = firmware
        self.host = host
        self.port = port


class HardwareRevisionUnsupportedError(SerialError):
    """Raised when the attached shield revision cannot safely program the chip.

    Chips whose bus-config routes VPP to bus line 11 (socket pin 21 on the
    DIP24_2716 / DIP24_2532 pinouts) need the 3-position JP4 header (RURP
    shield Rev 2.2 and later). Driving them on a shield without it is a
    chip-damage path,
    so the host refuses at connect time — before the operation-setup ack is
    answered and therefore before the firmware engages the VPP regulator.

    A SerialError subclass so callers already handling connect-time transport
    failures see it, but _probe_port catches it explicitly and re-raises rather
    than degrading it to "no programmer found" (an operator staring at a board
    that is plainly attached needs the real reason).

    `detected` carries the effective revision byte the firmware reported, or
    None when the firmware sent no revision in its ack.
    """

    def __init__(self, *args: object, detected: int | None = None) -> None:
        super().__init__(*args)
        self.detected = detected


class SupplyVoltageRefusedError(SerialError):
    """Raised when the programmer's supply does not match the chip's VCC.

    The firmware measures its supply rail and sends it in the operation-setup
    ack. The host compares it with the chip's operating VCC before it answers
    the ack, so the firmware has not powered anything for the operation yet.
    `--force` waives the refusal.

    `chip_mv` is the chip's operating VCC. `supply_mv` is the reading, or None
    when the firmware sent none (a 5 V supply is then assumed).
    """

    def __init__(self, *args: object, chip_mv: int, supply_mv: int | None) -> None:
        super().__init__(*args)
        self.chip_mv = chip_mv
        self.supply_mv = supply_mv


class EpromOperationError(Exception):
    """Custom exception for EPROM operation failures.

    `params` holds the decoded parameters of the firmware's error frame, when
    there was one.
    """

    def __init__(
        self,
        *args: object,
        error_code: int | None = None,
        params: tuple[Any, ...] = (),
    ) -> None:
        super().__init__(*args)
        self.error_code = error_code
        self.params = params


class ProtocolNotImplementedError(EpromOperationError):
    """Raised when firmware reports a protocol is not yet implemented (id 0xBB)."""

    pass


class ChipNotImplementedError(EpromOperationError):
    """Raised when the shield cannot do the operation on this chip.

    Fired by chip_resolver.resolve_chip from the chip's facts: no algorithm,
    a VPP above the shield's maximum, CE/OE or an address line on a pin the
    shield cannot drive, too few address lines, or (without --force) a VCC
    below 5V. It fires BEFORE any wire dict is built or serial byte emitted.

    This is distinct from ProtocolNotImplementedError, which is the firmware-side
    0xBB response ("protocol recognized but not yet implemented in firmware").
    """

    pass


class PageSizeUnavailableError(EpromOperationError):
    """Raised when a protocol 0x05 write targets a chip with no recorded page size.

    Fired by page_size_gate.require_page_size before any wire dict reaches the
    transport and before any serial byte is emitted — the host will not drive
    hardware for a protocol 0x05 chip whose page size is unknown. A guessed
    page size on this protocol destroys data in both directions, so absent
    evidence is never treated as safe.
    """

    pass


class PageAlignmentError(EpromOperationError):
    """Raised when a protocol 0x05 write's start address or payload length is
    not a whole multiple of the chip's page size.

    Fired by page_size_gate.require_page_alignment before any wire dict
    reaches the transport and before any serial byte is emitted, because a
    protocol 0x05 page commit erases every byte of the touched page that was
    not loaded, and that erase cannot be undone once the load has started.
    """

    pass


class NegativeStartAddressError(EpromOperationError):
    """Raised when a write's start address parses as negative.

    Fired by address_parser.require_non_negative_address, on every write
    family -- guarded or not -- before any wire dict reaches the transport
    and before any serial byte is emitted. Both the blank-guard's own region
    and --verify's region are derived from this same address, so a signed
    start would make the host compute a region it never actually wrote or
    read. A negative start is never treated as 0.
    """

    pass


class HardwareOperationError(Exception):
    """Custom exception for hardware operation failures."""

    pass


class FirmwareOperationError(Exception):
    """Custom exception for firmware operation failures."""

    pass


class FirmwareReleaseRefusedError(FirmwareOperationError):
    """Raised when this CLI refuses to flash a firmware release it cannot drive.

    Fired by fw_release_gate.require_installable_release. On the
    `--firmware-version` path it fires in cli_handlers.fw before any port opens
    and before any HTTP request. On every other path it fires in
    FirmwareManager.manage_firmware_update, after the release metadata fetch and
    before the download -- no byte reaches avrdude or the USB-HID loader.

    Raised when the release's feature version (major, minor) is above this
    CLI's, or when either version cannot be read. Nothing waives it; `--force`
    does not, because `--force` means "reinstall the same version" and is also
    a wire flag (FLAG_FORCE).

    Also raised when this CLI is a stable release and the firmware release is a
    pre-release. Nothing waives that refusal.

    A FirmwareOperationError, so cli_handlers.map_typed_errors renders it
    verbatim through the FirmwareOperationError arm.
    """

    pass


class ChipNotFoundError(Exception):
    """Raised when a chip name cannot be resolved in the database.

    Wired in chip_resolver.py.
    """

    pass


class AmbiguousChipNameError(ChipNotFoundError):
    """Raised when a chip name selects database rows that program differently
    (VPP, algorithm, chip ID or pulse width), so no one chip is named. The
    message lists a qualified name for each of them."""


class RefusedError(Exception):
    """The host refused the request before it opened the serial port.

    Raised by `firestarter.api.checks` for a request that cannot be done as
    asked: a negative address, a region past the end of the chip, a file
    shorter than the size, an option that cannot be combined with another.
    No byte reached the programmer. The message is the operator-facing text.
    The CLI shows it and exits with 2.
    """


class OperationCancelled(Exception):
    """The caller cancelled the operation through `firestarter.api`.

    The serial link is closed before this reaches the caller. A cancelled
    write or erase can leave the chip partly written or partly erased.
    """


class EraseUnsupportedError(RefusedError):
    """The shield cannot erase this chip. Refused before the port opens.

    The CLI exits 1 for it, or 0 with `--ignore-unsupported`.
    """


class OperationFailedError(Exception):
    """A chip operation started and failed. `firestarter.api` raises it.

    `cause` is the exception that ended the operation, when there is one: a
    `SerialError` (no programmer, a transport failure), an
    `EpromOperationError` (the firmware sent an error; `cause.error_code`
    names it), a `ValueError` (an address or size that does not parse) or an
    `OSError`. It is None when the programmer refused the setup without an
    error. The firmware's own error, if any, is also in `firmware_error_code`
    and `firmware_error_params`.
    """

    def __init__(
        self,
        message: str,
        *,
        cause: BaseException | None = None,
        firmware_error_code: int | None = None,
        firmware_error_params: tuple[Any, ...] = (),
        operation: str | None = None,
        landed: bool = False,
        transport: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.operation = operation
        self.landed = landed
        self.transport = (
            isinstance(cause, SerialError) if transport is None else transport
        )
        self.cause = cause
        self.firmware_error_code = firmware_error_code
        self.firmware_error_params = firmware_error_params
