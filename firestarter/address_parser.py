"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Address and size string parsing utilities.
"""

from firestarter.exceptions import NegativeStartAddressError


def parse_address(s: str | None) -> int | None:
    """Parse a hex or decimal address string.

    Returns None for None input. Raises ValueError on bad format.
    """
    if s is None:
        return None
    return int(s, 16) if "0x" in s.lower() else int(s)


# A size is written the same way as an address.
parse_size = parse_address


_NEGATIVE_ADDRESS_REFUSAL_FORMAT = (
    "{chip_name}: refused -- the start address {address_str!r} is negative."
)


def require_non_negative_address(chip_name: str, address_str: str | None) -> None:
    """Refuse a negative write start address before any port is opened.

    The wire address is unsigned, so a negative start cannot be sent, and the
    host would compare a region it never wrote. Raises
    `NegativeStartAddressError` for a start address that parses as negative
    (`-256` and `-0x100` alike). Returns `None` for `None`, for a non-negative
    address, and for an address that does not parse: a malformed address
    stays the job of the callers' own `parse_address` handling.
    """
    try:
        address = parse_address(address_str)
    except ValueError:
        return
    if address is not None and address < 0:
        raise NegativeStartAddressError(
            _NEGATIVE_ADDRESS_REFUSAL_FORMAT.format(
                chip_name=chip_name.upper(), address_str=address_str
            )
        )
