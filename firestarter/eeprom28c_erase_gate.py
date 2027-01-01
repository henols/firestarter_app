"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Erase policy for the protocol 0x0D (28C family) 5 V EEPROMs.

The 0x0D firmware erase is the datasheet Chip Erase (Chip Clear): VH (12 V) on
/OE, /CE low and a /WE pulse. Only a part whose datasheet gives this mode, and
rates /OE for VH, may get it. The catalog facts of the row tell which parts do:

- `can_erase` (infoic `flags` bit 0x10) set and no software data protection
  (`protect_off_before` / `protect_on_after`, bits 0x4000 / 0x8000): the
  datasheets give the Chip Erase with /OE at 12.0 V +/- 0.5 V and rate /OE to
  13.5 V (AT28C04, AT28C16, AT28C17, AT28C64, AT28PC64, Microchip 28C04A,
  28C16A, 28C17A, 28C64A, UPD28C64).
- `can_erase` set with software data protection: the datasheets do not agree.
  Some give only a software erase code and rate /OE to VCC + 0.3 V or 6.5 V
  (UPD28C256, M28010, AT28C040), so VH on /OE can damage them. Such a row gets
  the erase only with `oe_chip_erase`, a datasheet fact of
  `tools/oe_chip_erase.json`: the datasheet gives the Chip Erase with VH on /OE
  and rates /OE to 13.5 V (AT28C256, AT28C010).
- `can_erase` clear: no erase.

`erase_support.erase_accepted` uses this module, so the `FLAG_CAN_ERASE` bit,
the `info` "Can be erased" line, `dev test`'s plan and the `erase` command
agree. A refused part can still be cleared with a write of 0xFF bytes.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

EEPROM_28C_PROTOCOL_ID = 0x0D

# VH of the Chip Erase: 12.0 V +/- 0.5 V on /OE.
CHIP_ERASE_MV = 12000
CHIP_ERASE_LOW_MV = 11500
CHIP_ERASE_HIGH_MV = 12500

_REFUSAL_FORMAT = (
    "Erase not supported for {chip_name}. This chip has no chip erase that the "
    "programmer can use. To clear it, write a file of 0xFF bytes to it."
)


def oe_chip_erase(record: Mapping[str, Any]) -> bool:
    """True when the record is a 0x0D row whose part has the /OE Chip Erase."""
    return (
        record.get("protocol-id") == EEPROM_28C_PROTOCOL_ID
        and record.get("can-erase") is True
        and (
            record.get("oe-chip-erase") is True
            or not (record.get("protect-off-before") or record.get("protect-on-after"))
        )
    )


def is_affected(record: Mapping[str, Any]) -> bool:
    """True when the record is a 0x0D row without the /OE Chip Erase."""
    return record.get("protocol-id") == EEPROM_28C_PROTOCOL_ID and not oe_chip_erase(
        record
    )


def refusal_text(chip_name: str) -> str:
    """The refusal line that `firestarter erase` prints for these parts."""
    return _REFUSAL_FORMAT.format(chip_name=chip_name.upper())
