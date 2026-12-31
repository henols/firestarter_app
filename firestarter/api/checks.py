"""The checks the host makes before it opens the serial port.

Each check raises `RefusedError` with the operator-facing text, or returns.
The CLI and `firestarter.api.Session` both call them, so a library caller gets
the same refusals as the CLI.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from firestarter import eeprom28c_erase_gate, flash4_erase_gate, ram_test
from firestarter.address_parser import (
    parse_address,
    parse_size,
    require_non_negative_address,
)
from firestarter.api.types import Notice
from firestarter.constants import FIXED_VREFINT_MV
from firestarter.database import EpromDatabase
from firestarter.exceptions import (
    EraseUnsupportedError,
    NegativeStartAddressError,
    RefusedError,
)
from firestarter.sdp_capability import SDP_PROTOCOL_ID, sdp_capability

__all__ = [
    "PULSE_US_MAX",
    "PULSE_US_MIN",
    "CAL_READ_FAILED_TEXT",
    "CAL_OUT_OF_RANGE_TEXT",
    "CAL_VCC_MAX_V",
    "NO_BANDGAP_CAL_TEXT",
    "check_address_size",
    "check_erase_options",
    "check_pulse",
    "check_ram_test",
    "check_region",
    "check_vcc_reading",
    "check_write_options",
    "erase_chip_data",
    "pulse_notice",
    "sdp_decision",
    "skip_erase_notice",
]

PULSE_US_MIN = 1
PULSE_US_MAX = 65535

SIZE_TOO_SMALL_REFUSAL = "{eprom}: refused -- the size {size!r} is less than 1 byte."
EMPTY_INPUT_FILE_REFUSAL = "{eprom}: refused -- the input file is empty."
NEGATIVE_SECTOR_ADDRESS_REFUSAL = (
    "{eprom}: refused -- the sector address {address!r} is negative."
)
ERASE_SECTOR_BLANK_REFUSAL = (
    "{eprom}: refused -- ``-s``/``--sector-address`` cannot be combined "
    "with ``-b``/``--blank-check``: the post-erase check is whole-device "
    "and cannot follow a sector erase, and the host has no sector-size "
    "knowledge to scope it with."
)


def check_address_size(eprom: str, address: str | None, size: str | None) -> None:
    """Refuse a negative start address or a size below 1 byte.

    The firmware refuses both at setup, so without this check the operator
    sees only "no programmer found". A string that does not parse is not
    refused here: the operation's own parse reports it.
    """
    try:
        require_non_negative_address(eprom, address)
    except NegativeStartAddressError as e:
        raise RefusedError(str(e)) from e
    if size is not None:
        try:
            parsed_size = parse_size(size)
        except ValueError:
            return
        if parsed_size is not None and parsed_size < 1:
            raise RefusedError(
                SIZE_TOO_SMALL_REFUSAL.format(eprom=eprom.upper(), size=size)
            )


def check_region(
    eprom: str,
    chip_data: Mapping[str, Any],
    address: str | None,
    size: str | None,
    *,
    has_input: bool = False,
    input_length: int | None = None,
) -> None:
    """Refuse a verify or blank-check region that cannot be compared.

    `has_input` is true for a verify: `input_length` is then the length of
    the data to compare (None when the file cannot be read; the verify then
    reports that). Without `size` the region is the input's length (verify)
    or the rest of the chip from `address` (blank check).

    Refused: the checks of `check_address_size`; an input shorter than
    `size`; a start address at or past the end of the chip; an empty input;
    a region that runs past the end of the chip. A start equal to the chip
    size is refused; the last byte (`size - 1`) is a valid 1-byte region.
    """
    check_address_size(eprom, address, size)
    try:
        start = parse_address(address) if address is not None else 0
    except ValueError:
        return
    start = start or 0

    explicit_size: int | None = None
    if size is not None:
        try:
            explicit_size = parse_size(size)
        except ValueError:
            return

    if (
        explicit_size is not None
        and has_input
        and input_length is not None
        and input_length < explicit_size
    ):
        raise RefusedError(
            f"{eprom.upper()}: refused -- the input file is {input_length} "
            f"bytes, shorter than the requested --size of {explicit_size} "
            "bytes. Comparing only the overlap would silently under-check "
            "the file."
        )

    mem_size = chip_data.get("memory-size")
    if mem_size is not None and start >= mem_size:
        raise RefusedError(
            f"{eprom.upper()}: refused -- the start address 0x{start:X} is "
            f"at or past this chip's declared size (0x{mem_size:X})."
        )

    length: int | None
    if explicit_size is not None:
        length = explicit_size
    elif has_input:
        length = input_length
    elif mem_size is not None:
        length = mem_size - start
    else:
        length = None

    if explicit_size is None and has_input and length == 0:
        raise RefusedError(EMPTY_INPUT_FILE_REFUSAL.format(eprom=eprom.upper()))

    if length is not None and mem_size is not None and start + length > mem_size:
        raise RefusedError(
            f"{eprom.upper()}: refused -- the region 0x{start:X}-"
            f"0x{start + length:X} runs past this chip's declared size "
            f"(0x{mem_size:X})."
        )


def check_erase_options(
    eprom: str, sector_address: str | None, blank_check: bool
) -> None:
    """Refuse a sector erase with a blank check, and a negative sector address.

    The post-erase blank check is whole-device; after a sector erase it
    would report the rest of the chip as not blank. The host does not know
    the sector size, so it cannot scope the check.
    """
    if sector_address is not None and blank_check:
        raise RefusedError(ERASE_SECTOR_BLANK_REFUSAL.format(eprom=eprom.upper()))
    try:
        negative_sector = (parse_address(sector_address) or 0) < 0
    except ValueError:
        negative_sector = False
    if negative_sector:
        raise RefusedError(
            NEGATIVE_SECTOR_ADDRESS_REFUSAL.format(
                eprom=eprom.upper(), address=sector_address
            )
        )


def erase_chip_data(
    eprom: str, chip_data: Mapping[str, Any], record: Mapping[str, Any]
) -> dict[str, Any]:
    """The programmer data for an erase, or `EraseUnsupportedError`.

    The database leaves the erase flag clear for flash4, so `write` never
    carries it; the erase sets it for this command only. A 0x0D part without
    the software chip erase cannot be erased by this shield.
    """
    if eeprom28c_erase_gate.is_affected(
        record.get("protocol-id"), record.get("software-chip-erase")
    ):
        raise EraseUnsupportedError(eeprom28c_erase_gate.refusal_text(eprom))
    if flash4_erase_gate.is_flash4(chip_data):
        return flash4_erase_gate.with_erase_flag(chip_data)
    return dict(chip_data)


# --- write ------------------------------------------------------------------


def check_write_options(verify: bool, full: bool) -> None:
    """`full` applies to the read-back of a verify only."""
    if full and not verify:
        raise RefusedError(
            "full has no meaning without verify: there is no read-back "
            "comparison for it to apply to."
        )


def check_pulse(pulse_us: int | None) -> None:
    """A pulse-width override is 1 to 65535 us. This is the CLI's range, not
    a wire limit; the firmware refuses a pulse too wide for the chip."""
    if pulse_us is not None and not PULSE_US_MIN <= pulse_us <= PULSE_US_MAX:
        raise RefusedError(
            f"The pulse width {pulse_us} us is outside "
            f"{PULSE_US_MIN}-{PULSE_US_MAX} us."
        )


def pulse_notice(
    eprom: str, chip_data: Mapping[str, Any], pulse_us: int | None
) -> Notice | None:
    """The notice that the run does not use the database pulse width.

    Always given with an override, so a log kept without the command line
    still says which pulse was used.
    """
    if pulse_us is None:
        return None
    db_pulse = chip_data.get("pulse-delay", 0)
    db_shown = (
        f"{db_pulse} us" if db_pulse else "firmware default (database supplied none)"
    )
    return Notice(
        "warning",
        "pulse-override",
        f"{eprom.upper()}: --pulse-us {pulse_us} overrides the database "
        f"program pulse for this run ({db_shown} -> {pulse_us} us). "
        "This run's timing is NOT the database's.",
    )


def sdp_decision(
    eprom: str, db: EpromDatabase, skip_sdp_unlock: bool
) -> tuple[bool, Notice | None]:
    """Whether a write skips the firmware's SDP unlock, and why.

    On protocol 0x0D the firmware unlocks software data protection at the
    start of every write. On a part with no SDP decoder that unlock stores
    its command bytes as data, so the host skips it for every 0x0D part that
    `sdp_capability` refuses. The automatic unlock stays on for every other
    0x0D part: it is why no manual unlock command is needed. On another
    protocol the opt-out has no effect; the write goes on.
    """
    entry = db.get_eprom(eprom)
    is_0x0d = bool(entry) and entry.get("protocol-id") == SDP_PROTOCOL_ID
    allowed, reason = sdp_capability(eprom, db)
    if is_0x0d and not allowed and not skip_sdp_unlock:
        return True, Notice(
            "warning",
            "sdp-unlock-auto-skipped",
            f"{eprom.upper()}: auto-setting --skip-sdp-unlock on your behalf "
            f"({reason}). Firmware's automatic SDP unlock is keyed on "
            "protocol, not on this specific part, so without this the unlock "
            "sequence's command bytes would be stored as data at the "
            "bus-truncated magic addresses on a part with no SDP command "
            "decoder.",
        )
    if skip_sdp_unlock and not is_0x0d:
        observed = entry.get("protocol-id") if entry else None
        return True, Notice(
            "warning",
            "skip-sdp-unlock-no-effect",
            f"{eprom.upper()}: --skip-sdp-unlock has no effect on this chip's "
            f"protocol (observed protocol {observed!r}) — firmware "
            "only reads this bit on protocol 0x0D writes. Proceeding with a "
            "normal write.",
        )
    return skip_sdp_unlock, None


def skip_erase_notice(
    eprom: str, record: Mapping[str, Any] | None, skip_erase: bool
) -> Notice | None:
    """The notice that skip-erase does nothing on a protocol 0x0D write.

    The 28C write path does no erase. The flag is still sent, so a script
    that sets it for a mixed batch sends the same frames.
    """
    if skip_erase and record and record.get("protocol-id") == SDP_PROTOCOL_ID:
        return Notice(
            "warning",
            "skip-erase-no-effect",
            f"{eprom.upper()}: --skip-erase has nothing to skip on this "
            "chip's protocol — the 28C family's write path (protocol 0x0D) "
            "performs no erase step, so there is nothing here for this "
            "flag to skip; each page write applies directly. The family "
            "does have a standalone erase, reachable as `firestarter "
            "erase`, which this flag does not affect. Proceeding with a "
            "normal write.",
        )
    return None


# --- RAM test ---------------------------------------------------------------


def check_ram_test(eprom: str, record: Mapping[str, Any]) -> Notice | None:
    """Refuse a part the RAM test cannot run on. For a non-volatile part,
    return the notice that its data will be overwritten."""
    reason = ram_test.refusal_reason(record, eprom)
    if reason:
        raise RefusedError(reason)
    if ram_test.is_non_volatile(record):
        return Notice(
            "warning",
            "ram-test-overwrites",
            f"{eprom.upper()} is non-volatile: all data on this part will "
            "be overwritten.",
        )
    return None


# --- calibration ------------------------------------------------------------

CAL_VCC_MAX_V = 10.0
"""A plausibility bound for a 5 V supply pin, not a wire limit: the host
sends the bandgap, not the reading. A reading above it is a typo."""

NO_BANDGAP_CAL_TEXT = (
    "This board has no bandgap calibration. It reads the voltages against "
    f"its fixed internal reference ({FIXED_VREFINT_MV} mV)."
)
CAL_READ_FAILED_TEXT = (
    "Could not read the calibration. The firmware may be older than this CLI."
)
CAL_OUT_OF_RANGE_TEXT = (
    "Calibration refused. The result was outside 1000-1200 mV, which "
    "means the reading does not match this board. Check that the "
    "multimeter is on the 5V pin and that the value is in volts."
)


def check_vcc_reading(vcc_v: float) -> None:
    """A multimeter reading of the 5 V pin is above 0 and at most 10 V."""
    if not 0 < vcc_v <= CAL_VCC_MAX_V:
        raise RefusedError(
            f"The VCC reading {vcc_v:g} V is outside 0-{CAL_VCC_MAX_V:g} V."
        )
