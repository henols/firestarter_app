"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The Chip Erase of the protocol 0x0D (28C family) 5 V EEPROMs.

The firmware erase is the datasheet Chip Erase (Chip Clear): VH (12 V) on /OE,
/CE low and a /WE pulse. The `erase` command sends it for every 0x0D EEPROM.
The operator sets the rail with `firestarter vpe` before the erase.
"""

from __future__ import annotations

EEPROM_28C_PROTOCOL_ID = 0x0D

# VH of the Chip Erase: 12.0 V +/- 0.5 V on /OE.
CHIP_ERASE_MV = 12000
CHIP_ERASE_LOW_MV = 11500
CHIP_ERASE_HIGH_MV = 12500
