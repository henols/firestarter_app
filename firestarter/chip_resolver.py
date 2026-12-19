"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Single chokepoint between CLI dispatch and the EPROM database lookup/conversion.
"""

import logging
from typing import Any

from firestarter.command_frame import VPP_MAX_MV
from firestarter.database import ROM_CE, ROM_OE, EpromDatabase, pin_conversions
from firestarter.exceptions import (
    AmbiguousChipNameError,
    ChipNotFoundError,
    ChipNotImplementedError,
)

logger = logging.getLogger("Firestarter")

_NON_ZERO_WIRE_FIELDS = ("memory-size", "pin-count")

# The shield supplies a fixed 5V VCC. A chip whose operating VCC is below this
# runs out of its rating.
_SHIELD_MIN_VCC_MV = 4500


def _qualified_choices(name: str, db: EpromDatabase) -> list[str]:
    """The row `name` selects first, then each other row it selects that
    programs differently, all as qualified names. Empty when one row, or rows
    that program the same, are selected."""
    alternatives = db.ambiguous_alternatives(name)
    if not alternatives:
        return []
    raw_config, manufacturer = db.get_eprom_config(name)
    return [db.qualified_chip_name(name, raw_config, manufacturer), *alternatives]


def refuse_if_ambiguous(name: str, db: EpromDatabase) -> None:
    """Refuse a name that selects chips that program differently: guessing
    one would drive the wrong VPP, algorithm or timing."""
    choices = _qualified_choices(name, db)
    if choices:
        listed = ", ".join(f"'{c}'" for c in choices)
        raise AmbiguousChipNameError(
            f"'{name}' names chips that program differently. Name one: {listed}."
        )


def describe_ambiguity(name: str, db: EpromDatabase) -> str | None:
    """For display commands, which use the first row: the other rows `name`
    selects, or None."""
    choices = _qualified_choices(name, db)
    if not choices:
        return None
    others = ", ".join(f"'{c}'" for c in choices[1:])
    return (
        f"'{name}' also names chips that program differently: {others}. "
        f"This shows '{choices[0]}'."
    )


def _misdriven_control_pins(pin_map: dict | None, pin_count: int) -> list[int]:
    """Chip pins whose CE or OE function sits on a pin that the shield does not
    drive as CE or OE. The shield wires one socket pin per package to its CE
    driver and one to its OE driver."""
    if not isinstance(pin_map, dict) or pin_count not in pin_conversions:
        return []
    drivers = {
        line: pin
        for pin, line in pin_conversions[pin_count].items()
        if line in (ROM_CE, ROM_OE)
    }
    bad = set()
    for field, line in (("ce-pin", ROM_CE), ("oe-pin", ROM_OE)):
        pins = pin_map.get(field) or []
        if isinstance(pins, int):
            pins = [pins]
        bad.update(p for p in pins if p != drivers.get(line))
    return sorted(bad)


def resolve_chip(
    name: str, db: EpromDatabase | None = None, force: bool = False
) -> dict[str, Any]:
    """Resolve a chip name to its programmer-config dict.

    Looks ``name`` up in the EPROM database and converts the full record to the
    concise programmer format (the dict the firmware command builders consume).

    Raises ``ChipNotFoundError`` when the name resolves to no chip, and
    ``AmbiguousChipNameError`` (a ``ChipNotFoundError``) when the name selects
    rows that program differently; the message names each of them.

    Raises ``ChipNotImplementedError`` only when the operation cannot be done
    on this hardware, calculated from the chip's facts:

    - the row has no algorithm (no handler to dispatch to);
    - its memory size or pin count is 0;
    - its VPP is above what the shield can make;
    - its pin map puts CE, OE or an address line on a pin the shield cannot
      drive with that function;
    - its pin map has fewer address lines than the chip's size needs.

    A chip whose operating VCC is below the shield's 5V is refused unless
    ``force`` is true. With ``force`` the chip resolves and a warning is shown.

    The ``db`` parameter is a dependency-injection seam: tests pass
    ``EpromDatabase(skip_local_override=True)``. In production ``db`` is
    ``None`` and a default ``EpromDatabase()`` is constructed, which honours
    ``~/.firestarter`` overrides.
    """
    if db is None:
        db = EpromDatabase()

    raw_config, _manufacturer = db.get_eprom_config(name)
    if raw_config is None:
        raise ChipNotFoundError(name)
    refuse_if_ambiguous(name, db)

    algorithm = raw_config.get("programming", {}).get("algorithm", 0)
    if not algorithm:
        raise ChipNotImplementedError(
            f"{name}: no usable programming algorithm (protocol) defined — "
            "a chip entry must specify a non-zero 'algorithm' to be programmed"
        )

    electrical = raw_config.get("electrical", {})
    vpp_mv = electrical.get("vpp_mv")
    if isinstance(vpp_mv, int) and vpp_mv > VPP_MAX_MV:
        raise ChipNotImplementedError(
            f"{name}: the chip needs VPP {vpp_mv / 1000:g}V, but the shield can "
            f"supply at most {VPP_MAX_MV / 1000:g}V."
        )

    vcc_mv = electrical.get("vcc_mv")
    if isinstance(vcc_mv, int) and 0 < vcc_mv < _SHIELD_MIN_VCC_MV:
        if not force:
            raise ChipNotImplementedError(
                f"{name}: the chip's operating VCC is {vcc_mv / 1000:g}V, but the "
                "shield supplies 5V. Use --force to run it at 5V anyway."
            )
        logger.warning(
            f"{name}: the chip's operating VCC is {vcc_mv / 1000:g}V. "
            "The shield supplies 5V, which is above the chip's rating and can "
            "damage it."
        )

    full = db.get_eprom(name)
    data = db.convert_to_programmer(full) if full else None
    if not data:
        raise ChipNotFoundError(name)

    zero_fields = [key for key in _NON_ZERO_WIRE_FIELDS if not data.get(key)]
    if zero_fields:
        raise ChipNotImplementedError(
            f"{name}: the chip entry gives 0 for {', '.join(zero_fields)}. "
            "The programmer cannot use a value of 0 there."
        )

    pin_count = data["pin-count"]
    misdriven = _misdriven_control_pins(
        db.get_pin_map(pin_count, full.get("pin-map")), pin_count
    )
    if misdriven:
        raise ChipNotImplementedError(
            f"{name}: its pin map needs CE or OE on chip pins {misdriven}, but "
            "the shield drives CE and OE on other pins. The chip needs an "
            "adapter."
        )

    # The shield wires one socket pin to its CE driver and one to its OE
    # driver. get_bus_config gives an address pin there the ROM_CE / ROM_OE
    # sentinel, which is not a bus line the firmware can drive.
    bus = data.get("bus-config", {}).get("bus")
    if bus and {ROM_CE, ROM_OE} & set(bus):
        raise ChipNotImplementedError(
            f"{name}: its pin map puts an address line on a socket pin that the "
            "shield drives as CE or OE. The programmer cannot drive that "
            "address line. The chip needs an adapter."
        )
    if bus and data["memory-size"] > 1 << len(bus):
        raise ChipNotImplementedError(
            f"{name}: its pin map has {len(bus)} address lines, which reach "
            f"{1 << len(bus)} of its {data['memory-size']} bytes. The programmer "
            "cannot address the rest of the chip."
        )
    return data
