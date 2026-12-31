"""The chip operations that a chip supports: erase, blank check and chip ID.

A UI uses this to enable only the operations that a chip supports. Nothing here opens a port.

- Erase: the rule of the `erase` command (`erase_support.erase_supported`).
- Blank check: an electrically erasable chip or a UV-EPROM. An SRAM or FRAM has no blank state.
- Chip ID: the database has a chip ID for the chip.
"""

from __future__ import annotations

from dataclasses import dataclass

from firestarter import eeprom28c_erase_gate
from firestarter.database import EpromDatabase
from firestarter.erase_support import erase_supported, is_electrically_erasable
from firestarter.exceptions import ChipNotFoundError
from firestarter.protocols import SRAM_PROTOCOL_IDS

__all__ = ["ChipOperations", "OperationSupport", "chip_operations"]

UV_EPROM = "UV-EPROM"

NO_ERASE_UV = "A UV-EPROM is erased with UV light."
NO_ERASE_SRAM = "An SRAM or FRAM has no erase."
NO_ERASE = "The shield cannot erase this chip."
NO_BLANK_SRAM = "An SRAM or FRAM has no blank state."
NO_BLANK = "This chip type has no blank state."
NO_CHIP_ID = "The database has no chip ID for this chip."


@dataclass(frozen=True)
class OperationSupport:
    """Whether a chip supports an operation. `reason` tells the operator why not."""

    supported: bool
    reason: str = ""


SUPPORTED = OperationSupport(True)


@dataclass(frozen=True)
class ChipOperations:
    """The operations of one chip that not every chip supports."""

    chip: str
    erase: OperationSupport
    blank_check: OperationSupport
    chip_id: OperationSupport


def _is_sram(electrical_type: object, protocol: object) -> bool:
    return electrical_type == "SRAM" or protocol in SRAM_PROTOCOL_IDS


def _erase(
    chip: str, etype: object, protocol: object, software_chip_erase: object
) -> OperationSupport:
    if erase_supported(etype, protocol, software_chip_erase):
        return SUPPORTED
    if etype == UV_EPROM:
        return OperationSupport(False, NO_ERASE_UV)
    if _is_sram(etype, protocol):
        return OperationSupport(False, NO_ERASE_SRAM)
    if is_electrically_erasable(etype) and eeprom28c_erase_gate.is_affected(
        protocol, software_chip_erase
    ):
        return OperationSupport(False, eeprom28c_erase_gate.refusal_text(chip))
    return OperationSupport(False, NO_ERASE)


def _blank_check(etype: object, protocol: object) -> OperationSupport:
    if _is_sram(etype, protocol):
        return OperationSupport(False, NO_BLANK_SRAM)
    if is_electrically_erasable(etype) or etype == UV_EPROM:
        return SUPPORTED
    return OperationSupport(False, NO_BLANK)


def chip_operations(chip: str, *, db: EpromDatabase | None = None) -> ChipOperations:
    """Return which of erase, blank check and chip ID `chip` supports.

    Raises `ChipNotFoundError` when `chip` is not in the database.
    """
    record = (db or EpromDatabase()).get_eprom(chip)
    if not record:
        raise ChipNotFoundError(chip)
    etype = record.get("electrical-type")
    protocol = record.get("protocol-id")
    return ChipOperations(
        chip=chip,
        erase=_erase(chip, etype, protocol, record.get("software-chip-erase")),
        blank_check=_blank_check(etype, protocol),
        chip_id=SUPPORTED
        if record.get("chip-id")
        else OperationSupport(False, NO_CHIP_ID),
    )
