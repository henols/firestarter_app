"""
Project Name: Firestarter
Copyright (c) 2025 Henrik Olsson

Permission is hereby granted under MIT license.

Which chips `firestarter erase` can erase.

This is the one definition. `database.convert_to_programmer` uses it to set `FLAG_CAN_ERASE`, and
the firmware refuses an erase when that flag is clear. `info` uses it for its "Can be erased" line.
So the `info` line and the `erase` result cannot disagree.

Algorithm 5 (flash4) is excluded from the database flag, so a `write` never carries it: the flash4
page write erases each page internally. The `erase` command sets the flag for that one command
(`flash4_erase_gate.with_erase_flag`), and refuses firmware older than 3.2.2, which cannot run that
erase safely.

A protocol 0x0D row is excluded unless the part has the datasheet Chip Erase with VH on /OE,
which the catalog facts of the row tell. Refer to `eeprom28c_erase_gate`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from firestarter import eeprom28c_erase_gate
from firestarter.flash4_erase_gate import FLASH4_PROTOCOL_ID

ELECTRICALLY_ERASABLE_TYPES = frozenset({"EEPROM", "Flash/EEPROM"})


def is_electrically_erasable(electrical_type: Any) -> bool:
    """True when the chip type can be erased electrically. This is a chip property only."""
    return electrical_type in ELECTRICALLY_ERASABLE_TYPES


def erase_accepted(record: Mapping[str, Any]) -> bool:
    """True when the host sets `FLAG_CAN_ERASE`, so that the `erase` command can erase the chip.

    `record` is a chip record of `EpromDatabase` (`get_eprom`, `map_chip_record`).
    """
    algorithm = record.get("protocol-id")
    return (
        is_electrically_erasable(record.get("electrical-type"))
        and algorithm != FLASH4_PROTOCOL_ID
        and not eeprom28c_erase_gate.is_affected(record)
    )


def erase_supported(record: Mapping[str, Any]) -> bool:
    """True when the `erase` command can erase the chip.

    This is `erase_accepted`, and also a flash4 part: the `erase` command sets
    `FLAG_CAN_ERASE` for that one command.
    """
    return erase_accepted(record) or (
        is_electrically_erasable(record.get("electrical-type"))
        and record.get("protocol-id") == FLASH4_PROTOCOL_ID
    )
