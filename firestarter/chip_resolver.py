"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Single chokepoint between CLI dispatch and the EPROM database lookup/conversion.
"""

from typing import Any

from firestarter.database import ROM_CE, ROM_OE, EpromDatabase, pin_conversions
from firestarter.exceptions import (
    AmbiguousChipNameError,
    ChipNotFoundError,
    ChipNotImplementedError,
)

_NON_ZERO_WIRE_FIELDS = ("memory-size", "pin-count", "vpp_mv")

# The 0x10 (Intel 28F) handler routes 12V to socket pin 1 (CTRL_VPP_P1_ENABLE).
_INTEL_28F_ALGORITHM = 0x10

# The shield supplies a fixed 5V VCC. Must agree with SHIELD_MIN_VCC_MV in
# tools/build_db.py.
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


def resolve_chip(
    name: str, db: EpromDatabase | None = None, read_only_ok: bool = False
) -> dict[str, Any]:
    """Resolve a chip name to its programmer-config dict.

    Looks ``name`` up in the EPROM database and converts the full record to the
    concise programmer format (the dict the firmware command builders consume).

    Raises ``ChipNotFoundError`` when the name resolves to no chip — both a
    missing record (``get_eprom_config`` returns ``(None, None)``) and an empty
    conversion (``convert_to_programmer`` returns ``{}``) are treated as the
    not-found condition.

    Raises ``AmbiguousChipNameError`` (a ``ChipNotFoundError``) when the name
    selects rows that program differently; the message names each of them.

    Raises ``ChipNotImplementedError`` when the chip exists in the database but
    its ``support_status`` is not ``"supported"`` (covers protocol-not-implemented,
    adapter-required, and vpp-exceeds-max).  This guard fires BEFORE any wire dict
    is built or serial byte emitted — the host will not drive hardware for a
    non-supported chip.  The ``info``/``list``/``id`` display
    paths bypass ``resolve_chip`` entirely and are unaffected.

    The ``db`` parameter is a dependency-injection seam: tests pass
    ``EpromDatabase(skip_local_override=True)`` so no ``~/.firestarter`` overrides
    or serial I/O are involved. In production ``db`` is ``None`` and a default
    ``EpromDatabase()`` is constructed, which DOES honor ``~/.firestarter``
    overrides (bench/prod parity).

    A row with ``support_status`` ``read-only`` is safe to read and unsafe to
    write or erase. It resolves only when the caller passes
    ``read_only_ok=True``. The default refuses it, so a new command is safe
    until it opts in.
    """
    if db is None:
        db = EpromDatabase()

    # Read the raw config to access support_status (not carried through _map_data).
    raw_config, _manufacturer = db.get_eprom_config(name)

    # not-found takes priority over the support_status guard: an absent chip cannot
    # have a support_status, so raise ChipNotFoundError immediately.
    if raw_config is None:
        raise ChipNotFoundError(name)
    refuse_if_ambiguous(name, db)

    # Support-status guard: refuse every program-capable operation
    # for non-supported chips BEFORE convert_to_programmer builds any wire dict.
    # Driven by support_status, not the incidental electrical.type string.
    support_status = raw_config.get("support_status", "supported")
    if support_status == "read-only" and read_only_ok:
        pass
    elif support_status != "supported":
        reason = raw_config.get("unsupported_reason", "unsupported on this hardware")
        raise ChipNotImplementedError(f"{name}: {reason}")

    # Algorithm-presence guard: mirrors the firmware's
    # fail-closed protocol==0 -> 0xBB dispatch refusal. A chip entry
    # (built-in or user-override) whose programming.algorithm is absent or 0 has
    # no usable protocol to dispatch on and must be refused here, BEFORE
    # convert_to_programmer builds any wire dict or a serial byte is sent. A
    # non-zero-but-unknown algorithm is deliberately NOT refused here —
    # it falls through to the firmware's own fail-closed dispatch.
    algorithm = raw_config.get("programming", {}).get("algorithm", 0)
    if not algorithm:
        raise ChipNotImplementedError(
            f"{name}: no usable programming algorithm (protocol) defined — "
            "a chip entry must specify a non-zero 'algorithm' to be programmed"
        )

    # A 3V part runs out of its rating on the shield's 5V supply. A user
    # override that marks such a row supported is refused here, before any wire.
    vcc_mv = raw_config.get("electrical", {}).get("vcc_mv")
    if isinstance(vcc_mv, int) and 0 < vcc_mv < _SHIELD_MIN_VCC_MV:
        raise ChipNotImplementedError(
            f"{name}: the chip's operating VCC is {vcc_mv / 1000:g}V, but the "
            "shield supplies 5V. The programmer refuses the chip."
        )

    full = db.get_eprom(name)
    data = db.convert_to_programmer(full) if full else None
    if not data:
        raise ChipNotFoundError(name)

    # The firmware refuses a memory command whose memory-size, pin-count or
    # vpp_mv is 0 (MSG_ERR_BAD_COMMAND), so the port walk sees no programmer.
    # No shipped row has a 0 here; a user database override can.
    zero_fields = [key for key in _NON_ZERO_WIRE_FIELDS if not data.get(key)]
    if zero_fields:
        raise ChipNotImplementedError(
            f"{name}: the chip entry gives 0 for {', '.join(zero_fields)}. "
            "The programmer cannot use a value of 0 there."
        )

    # A pin map with fewer address lines than the chip's size needs would
    # repeat one window of the chip across the whole operation, silently.
    bus = data.get("bus-config", {}).get("bus")
    # The shield wires one socket pin to its CE driver and one to its OE
    # driver. get_bus_config gives an address pin there the ROM_CE / ROM_OE
    # sentinel, which is not a bus line the firmware can drive.
    if bus and {ROM_CE, ROM_OE} & set(bus):
        raise ChipNotImplementedError(
            f"{name}: its pin map puts an address line on a socket pin that the "
            "shield drives as CE or OE. The programmer cannot drive that "
            "address line."
        )
    if bus and data["memory-size"] > 1 << len(bus):
        raise ChipNotImplementedError(
            f"{name}: its pin map has {len(bus)} address lines, which reach "
            f"{1 << len(bus)} of its {data['memory-size']} bytes. The programmer "
            "cannot address the rest of the chip."
        )
    # The 0x10 handler puts 12V on socket pin 1, so a 0x10 chip whose bus uses
    # that pin (A18 on the SST28SF040 family) would take 12V on an address
    # line. Only a 32-pin chip has a pin there: a smaller chip sits
    # bottom-aligned, and none of its pins converts to the socket pin 1 line.
    # A read never starts the 0x10 high-voltage step, so a read-only row that the
    # caller opened for read passes.
    read_only_pass = support_status == "read-only" and read_only_ok
    if (
        bus
        and not read_only_pass
        and algorithm == _INTEL_28F_ALGORITHM
        and pin_conversions[32][1] in bus
    ):
        raise ChipNotImplementedError(
            f"{name}: algorithm 0x10 puts 12V on socket pin 1, but the chip's pin "
            "map uses pin 1 as an address line. The programmer refuses the chip."
        )
    return data
