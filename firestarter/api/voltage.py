"""The programming voltage of a chip: the rail it is on, its target and its acceptance window.

The operator sets the voltage with the shield potentiometer while `Session.read_voltage` reads
the rail. `rail_target` says which rail to read and which readings the firmware accepts. It
uses the same route rule and limits as the firmware (`eprom_rows.VPP_PATHS` and the `VPP_*`
values of `protocols`, generated from the same tables). Nothing here opens a port.
"""

from __future__ import annotations

from dataclasses import dataclass

from firestarter import eeprom28c_erase_gate, eprom_rows, protocols
from firestarter.constants import MARGIN_MODE_RAIL_MV
from firestarter.database import EpromDatabase
from firestarter.erase_support import erase_supported
from firestarter.exceptions import ChipNotFoundError
from firestarter.vpp_display import shows_programming_vpp

__all__ = ["RailTarget", "rail_target"]


@dataclass(frozen=True)
class RailTarget:
    """The programming voltage of a chip.

    `rail` is "VPP" (VPE through the drop resistor) or "VPE" (the regulator output): the rail
    the firmware uses for the chip, and the rail to read while the potentiometer is set.
    Below `low_mv` the firmware warns before a write; above `high_mv` it stops the write. For a
    0x0D chip with the Chip Erase the edges are those of the erase: VH on /OE.
    """

    chip: str
    rail: str
    target_mv: int
    low_mv: int
    high_mv: int


def _rail(protocol: int, target_mv: int) -> str:
    """The rail the firmware routes to the chip (`eprom_hv_route_mask`, `flash_intel`)."""
    if protocol in protocols.PIN1_VPP_PROTOCOL_IDS:
        return "VPE"
    if eprom_rows.VPP_PATHS.get(protocol) == "direct_vpe":
        return "VPE"
    if target_mv > protocols.VPP_DROP_PATH_MAX_MV:
        return "VPE"
    return "VPP"


def window(target_mv: int) -> tuple[int, int]:
    """`(low_mv, high_mv)`: the acceptance window of a reading for `target_mv`.

    The same integer arithmetic as the firmware's `mem_util_check_vpp_window`.
    """
    headroom = max(
        target_mv * protocols.VPP_HIGH_HEADROOM_PCT // 100,
        protocols.VPP_HIGH_HEADROOM_FLOOR_MV,
    )
    low = target_mv * (100 - protocols.VPP_LOW_TOLERANCE_PCT) // 100
    return low, target_mv + headroom


def rail_target(chip: str, *, db: EpromDatabase | None = None) -> RailTarget | None:
    """Return the programming voltage of `chip`, or None when the chip needs none.

    Raises `ChipNotFoundError` when `chip` is not in the database.
    """
    db = db or EpromDatabase()
    record = db.get_eprom(chip)
    if not record:
        raise ChipNotFoundError(chip)
    if record.get("protocol-id") == eeprom28c_erase_gate.EEPROM_28C_PROTOCOL_ID and (
        erase_supported(record)
    ):
        # The firmware Chip Erase puts the regulator output on /OE. It warns below VH min and
        # refuses above VH max; `--force` makes that a warning.
        return RailTarget(
            chip=str(record.get("name", chip)),
            rail="VPE",
            target_mv=eeprom28c_erase_gate.CHIP_ERASE_MV,
            low_mv=eeprom28c_erase_gate.CHIP_ERASE_LOW_MV,
            high_mv=eeprom28c_erase_gate.CHIP_ERASE_HIGH_MV,
        )
    protocol = record.get("protocol-id")
    pins = db.get_pin_map(record.get("pin-count"), record.get("pin-map"))
    if not isinstance(protocol, int) or not shows_programming_vpp(
        protocol, record.get("vpp_mv"), pins
    ):
        return None
    target_mv = int(record["vpp_mv"])
    if record.get("margin-mode"):
        # The firmware's MARGIN MODE pre-flight edge (`eprom_check_vpp`): it warns below
        # 12.50 V and refuses above it.
        low_mv = high_mv = MARGIN_MODE_RAIL_MV
    else:
        low_mv, high_mv = window(target_mv)
    return RailTarget(
        chip=str(record.get("name", chip)),
        rail=_rail(protocol, target_mv),
        target_mv=target_mv,
        low_mv=low_mv,
        high_mv=high_mv,
    )
