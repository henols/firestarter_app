"""The checks the host makes before it opens the serial port.

Each check raises `RefusedError` with the operator-facing text, or returns.
The CLI and `firestarter.api.Session` both call them, so a library caller gets
the same refusals as the CLI. Moved from `cli_handlers.py`; the texts are
unchanged.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from firestarter import dip24_2816_erase_gate, flash4_erase_gate
from firestarter.address_parser import (
    parse_address,
    parse_size,
    require_non_negative_address,
)
from firestarter.exceptions import (
    EraseUnsupportedError,
    NegativeStartAddressError,
    RefusedError,
)

__all__ = [
    "check_address_size",
    "check_erase_options",
    "check_region",
    "erase_chip_data",
]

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
    carries it; the erase sets it for this command only. A DIP24 2816 part
    cannot be erased by this shield.
    """
    if dip24_2816_erase_gate.is_affected(record.get("pin-map")):
        raise EraseUnsupportedError(dip24_2816_erase_gate.refusal_text(eprom))
    if flash4_erase_gate.is_flash4(chip_data):
        return flash4_erase_gate.with_erase_flag(chip_data)
    return dict(chip_data)
