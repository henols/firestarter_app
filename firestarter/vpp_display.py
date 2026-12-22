"""
Project Name: Firestarter
Copyright (c) 2025 Henrik Olsson

Permission is hereby granted under MIT license.

Which database rows show `electrical.vpp_mv` as a programming VPP.

The generator writes `vpp_mv` only on the rows of a protocol that programs with VPP
(`PROGRAMMING_VPP_PROTOCOL_IDS`). A row from a user override can still carry a `vpp_mv` on another
protocol. It is not a programming VPP, and the firmware never turns on the VPP regulator for these
protocols. `tools/build_db.py` uses this function to warn about a high-voltage row with no usable
VPP.

A row on a VPP protocol shows a VPP only when its pin map has a `vpp-pin`. The SST28SF040 rows
are protocol 0x10, but their pin map has no VPP pin, so the generator writes their `vpp_mv` as 0.

Polarity: fail closed. Only the protocols in `PROGRAMMING_VPP_PROTOCOL_IDS` show a VPP. An unknown
protocol shows no VPP. The worst case of that choice is a missing line in `info`. The worst case of
the other choice is a wrong voltage that the operator can set on the potentiometer.
"""

from __future__ import annotations

from typing import Any

from firestarter.protocols import PROGRAMMING_VPP_PROTOCOL_IDS


def shows_programming_vpp(algorithm: Any, vpp_mv: Any, pins: Any) -> bool:
    """True when the row's `vpp_mv` is a programming VPP that `info` and `list` must show.

    `pins` is the `pins` dict of the row's pin map, or None when the map is unknown.
    `vpp_mv` can be a string in a user override entry, so the value is converted here.
    """
    if algorithm not in PROGRAMMING_VPP_PROTOCOL_IDS:
        return False
    if not isinstance(pins, dict) or "vpp-pin" not in pins:
        return False
    try:
        return int(vpp_mv or 0) > 0
    except (TypeError, ValueError):
        return False
