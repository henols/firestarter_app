"""SDP (Software Data Protection) capability of a protocol 0x0D chip.

The answer is a fact of the chip: `programming.protect_on_after` in the chip
database, decoded from the upstream catalog (`infoic.xml`) flags bit 15
(MP_PROTECT_AFTER). A chip without it has no SDP command decoder, so the SDP
sequences would be stored as data at the bus-truncated magic addresses.

Bit 15 is NOT a page-write proxy: it disagrees with `page_size > 1` on
12 of the 84 entries, so do not substitute one for the other.
"""

from __future__ import annotations

from collections.abc import Mapping

# Import purity: the module's top-level imports are standard library only
# ({"__future__", "collections.abc", "typing"}) plus firestarter.protocols, the
# generated protocol table, which is itself standard library only — no click,
# no serial, no other firestarter.* imports.
from typing import Any

from firestarter.protocols import PROTOCOLS

# The DB's `protocol-id` value (mirrored from `programming.algorithm` by
# `database.py:_map_data`) that identifies the `0x0D` / EEPROM_PARALLEL
# dispatch bucket this predicate is scoped to. Read `protocol-id` from
# `db.get_eprom()`'s output — never `algorithm` from `resolve_chip()` /
# `convert_to_programmer()`, which do not carry this key.
(SDP_PROTOCOL_ID,) = (
    protocol_id
    for protocol_id, (_, family, _) in PROTOCOLS.items()
    if family == "eeprom_28c"
)

# Reason fragments. Tests assert on these, so they are short phrases rather
# than whole sentences.
REASON_NOT_FOUND = "not found in the chip database"
REASON_WRONG_PROTOCOL = "SDP lock/unlock applies only to protocol 0x0D parallel EEPROMs"
REASON_NOT_CAPABLE = (
    "has no software data protection (infoic.xml flags bit 15 is clear)"
)
REASON_ALLOWED = "SDP-capable per infoic.xml flags bit 15"


def split_part_number_tokens(part_number: str) -> tuple[str, ...]:
    """Comma-split a DB `part_number` string into uppercased alias tokens.

    Rule: key on the exact token as it appears in `part_number`; do **not**
    strip parentheticals — stripping collapses `AT28C64B(Non-Standard)` onto
    the separate `AT28C64B` entry and produces a spurious MIXED verdict
    (`120-SDP-PARTITION.md` §5), and it makes the key not a function of one
    entry.
    """
    return tuple(
        token.strip().upper() for token in part_number.split(",") if token.strip()
    )


def sdp_capability_for_entry(
    entry: Mapping[str, Any] | None, display_name: str
) -> tuple[bool, str]:
    """Decide SDP capability for a `db.get_eprom()`-shaped full entry dict.

    Pure: no serial, no Click, no DB construction, no file I/O.
    """
    if not entry:
        return False, f"{display_name.upper()}: {REASON_NOT_FOUND}"

    if "protocol-id" not in entry:
        raise KeyError(
            f"sdp_capability_for_entry: entry for {display_name.upper()!r} has no "
            "'protocol-id' key. This is very likely the *programmer* dict "
            "returned by resolve_chip()/convert_to_programmer(), which carries "
            "neither 'protocol-id' nor 'name' — pass the full dict returned by "
            "db.get_eprom() instead."
        )

    protocol_id = entry["protocol-id"]
    if protocol_id != SDP_PROTOCOL_ID:
        return False, (
            f"{display_name.upper()}: {REASON_WRONG_PROTOCOL} "
            f"(observed protocol 0x{protocol_id:02X})"
        )

    if not entry.get("protect-on-after"):
        return False, (
            f"{display_name.upper()}: {REASON_NOT_CAPABLE}. The SDP command "
            "sequence would be stored as data at the bus-truncated magic "
            "addresses."
        )

    return True, f"{display_name.upper()}: {REASON_ALLOWED}"


def sdp_capability(chip_name: str, db: Any) -> tuple[bool, str]:
    """Name-keyed SDP capability predicate: `sdp_capability_for_entry(db.get_eprom(chip_name), chip_name)`.

    Mechanism correction: an earlier design said "no DB-loader coupling",
    which is **not achievable** — the predicate needs the part number, and
    `resolve_chip`'s programmer dict carries neither `protocol-id` nor `name`
    nor any part number (RESEARCH F-06, measured). The predicate is therefore
    **name-keyed** with an injected `db`; the semantics (pure function, no
    serial, no Click, `-> (allowed, reason)`) are preserved.

    The entry this function evaluates is the entry `db.get_eprom` **actually
    chose** — never the user's typed string — because `get_eprom_config`
    returns the first alias match in DB iteration order and two entries can
    match the same paren-stripped alias.
    """
    return sdp_capability_for_entry(db.get_eprom(chip_name), chip_name)
