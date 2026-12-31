"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Erase-refusal policy for the protocol 0x0D (28C family) 5 V EEPROMs.

The 0x0D firmware erase is a software sequence: an SDP-disable prefix, then the
six-byte chip erase code (AAh/55h/80h/AAh/55h/10h at 5555h/2AAAh). Only some
parts decode that code. On a part that does not, each of those writes stores a
byte as data, and the firmware then reports a successful erase. The other
whole-chip clear of these parts ("Chip Erase" or "Chip Clear" in their
datasheets) needs 12 V on OE, which the firmware never applies.

The database row of a part that decodes the code has
`programming.software_chip_erase` (`tools/software_chip_erase.json`). Every
other 0x0D row is refused. `erase_support.erase_accepted` uses this module, so
the `FLAG_CAN_ERASE` bit, the `info` "Can be erased" line, `dev test`'s plan and
the `erase` command agree.

Polarity: fails CLOSED. A 0x0D row without the fact is refused.
"""

from __future__ import annotations

from typing import Any

EEPROM_28C_PROTOCOL_ID = 0x0D

_REFUSAL_FORMAT = (
    "Erase not supported for {chip_name}. This chip has no software chip "
    "erase: an erase would store bytes in it as data. To clear it, write a "
    "file of 0xFF bytes to it."
)


def is_affected(algorithm: Any, software_chip_erase: Any) -> bool:
    """True when the row is a 0x0D row without the software chip erase."""
    return algorithm == EEPROM_28C_PROTOCOL_ID and software_chip_erase is not True


def refusal_text(chip_name: str) -> str:
    """The refusal line that `firestarter erase` prints for these parts."""
    return _REFUSAL_FORMAT.format(chip_name=chip_name.upper())
