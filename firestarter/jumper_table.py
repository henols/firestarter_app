"""
Project Name: Firestarter
Copyright (c) 2025 Henrik Olsson

Permission is hereby granted under MIT license.

Shield jumper settings for each pin map, for the three RURP revision families.

`firestarter info` shows the jumper settings from this table only. The table has one entry for each
key in `data/pinouts.json`. Each entry records where the pin map's VPP lands in the 32-pin socket
and what the chip's pin 1 carries. The jumper cells follow from those two facts. A test compares
the two recorded facts with the values that `derive_vpp_landing` and `derive_pin1_signal` calculate
from `pinouts.json`. So if a pin map moves VPP, the test fails until someone reviews its entry.

No shield revision can sense JP4 or JP5, and the revision byte cannot tell Rev 2.0 from Rev 2.2.
For this reason `info` shows all three revision blocks for every chip.

Polarity: fail closed. A pin map with no entry, for example a user pin map in
`~/.firestarter/pin-maps.json`, gets no jumper settings. It gets `NO_ENTRY_FORMAT` instead. If the
lookup failed open, it could show a guessed setting. A guessed JP4 setting can connect VPE to a
live address pin.

Sources:

- Rev 0/1 (JP1, JP2, JP3): `firestarter_fw/document/rurp_schematics_rev1.pdf`. The title block
  reads "Rev: 0". Rev 0 and Rev 1 have the same jumper circuits.
  - JP1 common goes to socket pin 28. Its other pins are the A13 net and +5 V.
  - JP2 common goes to socket pin 30. Its other pins are +5 V and the A17 net.
  - JP3 common is the Q8 collector (the pin-1 VPE switch). Its other pins are socket pin 3 (the
    "28pin" side) and socket pin 1 (the "32pin" side).
  - No Rev 0/1 path reaches socket pin 25.
- Rev 2.x (JP4): the Rev 2.3 schematic,
  `Memory_Datasheets/07/RURP_Rev2.3.kicad_sch` in `datasheets/` of
  henols/firestarter_protocol_tests, and a bench probe of a Rev 2.2 shield.
  - The JP4 common pad goes to socket pin 1, which carries the pin-1 VPP node through the bridged
    JP5.
  - Rev 2.2 and later: the pole toward the board edge goes to socket pin 3 (28-pin pin 1). The pole
    toward the ZIF socket goes to socket pin 25 (24-pin pin 21).
  - Rev 2.0/2.1: two positions. The "Closed" destination is inferred to be socket pin 3, but no one
    has measured it. The entries that depend on it have `probe_pending=True`.
- Rev 2.x socket pin 30: the Rev 2.1 and Rev 2.3 schematics,
  `RURP_Rev2.1.kicad_sch` and `RURP_Rev2.3.kicad_sch` in the same directory, which have
  the same circuit. No jumper reaches socket pin 30. Q10 (MMBT3906, emitter on +5 V) drives it high while the
  A17 net (U4 pin 15, bus line 20) is high, through R22 and Q9 (MMBT3904). Otherwise R18 (4k7)
  pulls it to GND.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from firestarter.database import ROM_CE, ROM_OE, pin_conversions

# An address line at or above this bit on socket pin 1 shares that pin with
# the JP5-switched programming rail on RURP Rev 2.x, so JP5 must be cut.
GATED_ADDRESS_BIT = 19

# ---------------------------------------------------------------------------
# Where VPP lands, and what the chip's pin 1 carries
# ---------------------------------------------------------------------------


class VppLanding(Enum):
    """The place where a pin map's programming VPP lands in the 32-pin socket."""

    SOCKET_1 = "socket pin 1"
    SOCKET_3 = "socket pin 3"
    SOCKET_25 = "socket pin 25"
    OE = "the OE line"
    NONE = "none"


_SOCKET_PIN_TO_LANDING = {
    1: VppLanding.SOCKET_1,
    3: VppLanding.SOCKET_3,
    25: VppLanding.SOCKET_25,
}

# The shield bus line of each 32-pin socket pin. A 24-pin or 28-pin chip sits at the bottom of the
# socket, so its pin N reaches the same bus line as one socket pin. The offset therefore comes from
# `pin_conversions` and is not written here a second time.
_SOCKET_PIN_BY_BUS_LINE = {
    line: socket_pin
    for socket_pin, line in pin_conversions[32].items()
    if line not in (ROM_CE, ROM_OE)
}


def socket_pin_for(chip_pin: int, pin_count: int) -> int | None:
    """Return the 32-pin socket pin under `chip_pin`, or None if the shield has no bus line there."""
    line = pin_conversions.get(pin_count, {}).get(chip_pin)
    if line is None:
        return None
    return _SOCKET_PIN_BY_BUS_LINE.get(line)


def _pin_list(pins: Mapping[str, Any], key: str) -> list:
    value = pins.get(key)
    return value if isinstance(value, list) else []


def derive_vpp_landing(pins: Mapping[str, Any], pin_count: int) -> VppLanding | None:
    """Calculate where the VPP of one `pinouts.json` `pins` dict lands.

    Returns None when the VPP pin does not reach a socket pin that the table knows. The caller must
    treat None as "unknown", never as `VppLanding.NONE`.
    """
    vpp = _pin_list(pins, "vpp-pin")
    if not vpp:
        return VppLanding.NONE
    if vpp == _pin_list(pins, "oe-pin"):
        return VppLanding.OE
    socket_pin = socket_pin_for(vpp[0], pin_count)
    if socket_pin is None:
        return None
    return _SOCKET_PIN_TO_LANDING.get(socket_pin)


def derive_pin1_signal(pins: Mapping[str, Any]) -> str:
    """Return the signal on the chip's pin 1: "VPP", "NC", "HIGH", "WE", "A<n>", or "UNASSIGNED".

    "HIGH" is a control input that the map holds high, for example /RESET.
    """
    if 1 in _pin_list(pins, "vpp-pin"):
        return "VPP"
    if 1 in _pin_list(pins, "nc-pin"):
        return "NC"
    if 1 in _pin_list(pins, "static-high-pins"):
        return "HIGH"
    if 1 in _pin_list(pins, "rw-pin"):
        return "WE"
    address = _pin_list(pins, "address-bus-pins")
    if 1 in address:
        return f"A{address.index(1)}"
    return "UNASSIGNED"


# ---------------------------------------------------------------------------
# Jumper positions
# ---------------------------------------------------------------------------


class Jp1(Enum):
    """Rev 0/1 JP1: socket pin 28 to the A13 net, or to +5 V (24-pin VCC)."""

    A13 = "A13"
    VCC = "5V"


class Jp2(Enum):
    """Rev 0/1 JP2: socket pin 30 to +5 V (28-pin VCC), or to the A17 net."""

    VCC = "5V"
    A17 = "A17"
    DOES_NOT_MATTER = "does not matter"


class Jp3(Enum):
    """Rev 0/1 JP3: the pin-1 VPE switch to socket pin 3 ("28pin") or socket pin 1 ("32pin")."""

    PIN28 = "28pin"
    PIN32 = "32pin"
    NO_JUMPER = "no jumper"
    DOES_NOT_MATTER = "does not matter"


class Jp4Rev20(Enum):
    """Rev 2.0/2.1 JP4, two positions."""

    OPEN = "Open"
    CLOSED = "Closed"
    DOES_NOT_MATTER = "does not matter"


class Jp4Rev22(Enum):
    """Rev 2.2 and later JP4, three positions. There is no "does not matter" value.

    On these revisions the 24-pin pole connects socket pin 1 to socket pin 25. On a 28-pin or 32-pin
    chip, socket pin 25 is a live pin. So every chip that does not use JP4 gets "no jumper".
    """

    NO_JUMPER = "no jumper"
    POLE_28 = "28-pin pole, toward the board edge"
    POLE_24 = "24-pin pole, toward the ZIF socket"


class Note(Enum):
    """A note that a revision block shows under its jumper lines."""

    VPP_UNREACHABLE = "vpp_unreachable"
    JP5_A19 = "jp5_a19"


# ---------------------------------------------------------------------------
# Operator text (ASD-STE100). Tests import these constants.
# ---------------------------------------------------------------------------

REV01_KEY = "0 & 1"
REV20_KEY = "2.0 & 2.1"
REV22_KEY = "2.2 and later"

JP4_SILKSCREEN_RULE = '"Only for ROMs with VPP on P1"'
# Rev 2.2 and later have no JP4 silkscreen rule. The choices are the three header positions.
JP4_REV22_CHOICES = "board edge, ZIF socket or no jumper"

VPP_UNREACHABLE_TEXT = "Not supported on this revision."
JP5_A19_TEXT = "Cut JP5."
NO_ENTRY_FORMAT = (
    "No jumper data for pin map {pin_map}. "
    "Do not use the jumper settings of a different chip."
)

NOTE_TEXT = {
    Note.VPP_UNREACHABLE: VPP_UNREACHABLE_TEXT,
    Note.JP5_A19: JP5_A19_TEXT,
}

# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class JumperEntry:
    """The jumper settings of one pin map on each revision family."""

    vpp_lands: VppLanding
    pin1_signal: str
    jp1: Jp1
    jp2: Jp2
    jp3: Jp3
    rev20_jp4: Jp4Rev20
    rev22_jp4: Jp4Rev22
    probe_pending: bool = False


# ---------------------------------------------------------------------------
# Notes: calculated from the pin-map facts, never written for a pin-map key
# ---------------------------------------------------------------------------


def _pin1_address_bit(pin1_signal: str) -> int | None:
    """Return n when pin 1 carries address line An, else None."""
    if pin1_signal.startswith("A") and pin1_signal[1:].isdigit():
        return int(pin1_signal[1:])
    return None


def notes_for(entry: JumperEntry) -> dict[str, tuple[Note, ...]]:
    """Return the notes of each revision family, from `vpp_lands` and `pin1_signal` only.

    - VPP on socket pin 25 (24-pin chip pin 21): only the Rev 2.2 and later JP4 reaches that pin.
      Rev 0/1 and Rev 2.0/2.1 cannot switch VPP on that pin.
    - An address line at or above A19 on pin 1 (`GATED_ADDRESS_BIT`): on Rev 2.x, that bus line
      is the pin-1 VPP switch, which reaches socket pin 1
      through the bridged JP5. Rev 0/1 drives the line as a logic level through D33. Only a 32-pin
      chip has an address line this high, so chip pin 1 is socket pin 1.
    """
    rev01: list[Note] = []
    rev20: list[Note] = []
    rev22: list[Note] = []
    if entry.vpp_lands is VppLanding.SOCKET_25:
        rev01.append(Note.VPP_UNREACHABLE)
        rev20.append(Note.VPP_UNREACHABLE)
    bit = _pin1_address_bit(entry.pin1_signal)
    if bit is not None and bit >= GATED_ADDRESS_BIT:
        rev20.append(Note.JP5_A19)
        rev22.append(Note.JP5_A19)
    return {REV01_KEY: tuple(rev01), REV20_KEY: tuple(rev20), REV22_KEY: tuple(rev22)}


JUMPER_TABLE: Mapping[str, JumperEntry] = {
    # --- 24-pin. JP1 feeds VCC to socket pin 28 (chip pin 24). Socket pins 1-4 and 29-32 are empty,
    # so JP2 does not matter, and Rev 2.0/2.1 JP4 joins two empty socket pins (not measured, see
    # `probe_pending`).
    "DIP24_2716": JumperEntry(
        vpp_lands=VppLanding.SOCKET_25,
        pin1_signal="A7",
        jp1=Jp1.VCC,
        jp2=Jp2.DOES_NOT_MATTER,
        jp3=Jp3.DOES_NOT_MATTER,
        rev20_jp4=Jp4Rev20.DOES_NOT_MATTER,
        rev22_jp4=Jp4Rev22.POLE_24,
        probe_pending=True,
    ),
    "DIP24_2532": JumperEntry(
        vpp_lands=VppLanding.SOCKET_25,
        pin1_signal="A7",
        jp1=Jp1.VCC,
        jp2=Jp2.DOES_NOT_MATTER,
        jp3=Jp3.DOES_NOT_MATTER,
        rev20_jp4=Jp4Rev20.DOES_NOT_MATTER,
        rev22_jp4=Jp4Rev22.POLE_24,
        probe_pending=True,
    ),
    # VPP shares OE (chip pin 20, Q6). On Rev 2.2 and later the 24-pin pole joins socket pin 1 to A11.
    "DIP24_2732": JumperEntry(
        vpp_lands=VppLanding.OE,
        pin1_signal="A7",
        jp1=Jp1.VCC,
        jp2=Jp2.DOES_NOT_MATTER,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.DOES_NOT_MATTER,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
        probe_pending=True,
    ),
    # No VPP. WE is chip pin 21 (socket pin 25), so the Rev 2.2 and later 24-pin pole would join it to
    # socket pin 1.
    "DIP24_2816": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="A7",
        jp1=Jp1.VCC,
        jp2=Jp2.DOES_NOT_MATTER,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.DOES_NOT_MATTER,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
        probe_pending=True,
    ),
    "DIP24_6116": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="A7",
        jp1=Jp1.VCC,
        jp2=Jp2.DOES_NOT_MATTER,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.DOES_NOT_MATTER,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
        probe_pending=True,
    ),
    # --- 28-pin. JP1 gives A13 to socket pin 28 (chip pin 26). JP2 gives +5 V to socket pin 30
    # (chip pin 28, VCC). Chip pin 1 is socket pin 3.
    # Chip pin 26 is NC on this map, so JP1 is A13 only to agree with DIP28_27128.
    "DIP28_2764": JumperEntry(
        vpp_lands=VppLanding.SOCKET_3,
        pin1_signal="VPP",
        jp1=Jp1.A13,
        jp2=Jp2.VCC,
        jp3=Jp3.PIN28,
        rev20_jp4=Jp4Rev20.CLOSED,
        rev22_jp4=Jp4Rev22.POLE_28,
        probe_pending=True,
    ),
    "DIP28_27128": JumperEntry(
        vpp_lands=VppLanding.SOCKET_3,
        pin1_signal="VPP",
        jp1=Jp1.A13,
        jp2=Jp2.VCC,
        jp3=Jp3.PIN28,
        rev20_jp4=Jp4Rev20.CLOSED,
        rev22_jp4=Jp4Rev22.POLE_28,
        probe_pending=True,
    ),
    "DIP28_27011": JumperEntry(
        vpp_lands=VppLanding.SOCKET_3,
        pin1_signal="VPP",
        jp1=Jp1.A13,
        jp2=Jp2.VCC,
        jp3=Jp3.PIN28,
        rev20_jp4=Jp4Rev20.CLOSED,
        rev22_jp4=Jp4Rev22.POLE_28,
        probe_pending=True,
    ),
    "DIP28_27256": JumperEntry(
        vpp_lands=VppLanding.SOCKET_3,
        pin1_signal="VPP",
        jp1=Jp1.A13,
        jp2=Jp2.VCC,
        jp3=Jp3.PIN28,
        rev20_jp4=Jp4Rev20.CLOSED,
        rev22_jp4=Jp4Rev22.POLE_28,
        probe_pending=True,
    ),
    # VPP shares OE (Q6). Chip pin 1 is A15, so the pin-1 VPE switch must not reach it.
    "DIP28_27512": JumperEntry(
        vpp_lands=VppLanding.OE,
        pin1_signal="A15",
        jp1=Jp1.A13,
        jp2=Jp2.VCC,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    "DIP28_28C256": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="A14",
        jp1=Jp1.A13,
        jp2=Jp2.VCC,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # The DIP28_28C256 settings. Chip pin 1 is WE, on the same socket pin as A14 of the 28C256.
    "DIP28_AT29C256": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="WE",
        jp1=Jp1.A13,
        jp2=Jp2.VCC,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # Chip pin 26 is NC on these maps, so JP1 is A13 only to agree with the other 28-pin maps.
    "DIP28_28C64": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="NC",
        jp1=Jp1.A13,
        jp2=Jp2.VCC,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    "DIP28_6264": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="NC",
        jp1=Jp1.A13,
        jp2=Jp2.VCC,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # The DIP28_6264 settings. Pin 26 is not held high: the A13 net stays low.
    "DIP28_NVRAM_8K": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="NC",
        jp1=Jp1.A13,
        jp2=Jp2.VCC,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # --- 32-pin. JP1 gives A13 to socket pin 28. JP2 gives A17 to socket pin 30. Chip pin 1 is
    # socket pin 1. On Rev 2.x, VPP reaches socket pin 1 through the bridged JP5, and JP4 stays open.
    "DIP32_STD": JumperEntry(
        vpp_lands=VppLanding.SOCKET_1,
        pin1_signal="VPP",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.PIN32,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    "DIP32_27C020": JumperEntry(
        vpp_lands=VppLanding.SOCKET_1,
        pin1_signal="VPP",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.PIN32,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # Pins 1, 28, 30 and 32 have the DIP32_27C020 functions; pin 31 is WE, not PGM.
    "DIP32_28F020": JumperEntry(
        vpp_lands=VppLanding.SOCKET_1,
        pin1_signal="VPP",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.PIN32,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # Pins 1, 28, 30 and 32 have the DIP32_27C020 functions; only pins 2 and 24 differ.
    "DIP32_27C301": JumperEntry(
        vpp_lands=VppLanding.SOCKET_1,
        pin1_signal="VPP",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.PIN32,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # VPP shares OE. Chip pin 1 is A19. Cut JP5 before a write or erase.
    "DIP32_27C801": JumperEntry(
        vpp_lands=VppLanding.OE,
        pin1_signal="A19",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    "DIP32_SST39SF040": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="A18",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # The DIP32_28F020 settings. JP2 gives socket pin 30 the A17 net, which holds RP# high.
    "DIP32_28F001BX": JumperEntry(
        vpp_lands=VppLanding.SOCKET_1,
        pin1_signal="VPP",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.PIN32,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # The DIP32_SST39SF040 settings. Chip pin 1 is /RESET, held high on the A18 bus line.
    "DIP32_29F002": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="HIGH",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # The DIP32_SST39SF040 settings. WE is on chip pin 29, which needs no jumper.
    "DIP32_SRAM": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="A18",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # The DIP32_SRAM settings. JP2 gives socket pin 30 the A17 net, which holds CS2 high.
    "DIP32_SRAM_CS2": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="NC",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    # The 128K 0x0E NVRAM rows use the same jumpers as DIP32_SRAM_CS2. The pin map drives no bus
    # line 20, so the A17 net stays low and socket pin 30 stays low: on Rev 0/1 through JP2, on
    # Rev 2.x through R18.
    "DIP32_NVRAM_128K": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="NC",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
    "DIP32_28C040": JumperEntry(
        vpp_lands=VppLanding.NONE,
        pin1_signal="A18",
        jp1=Jp1.A13,
        jp2=Jp2.A17,
        jp3=Jp3.NO_JUMPER,
        rev20_jp4=Jp4Rev20.OPEN,
        rev22_jp4=Jp4Rev22.NO_JUMPER,
    ),
}


def lookup(pin_map_key: str | None) -> JumperEntry | None:
    """Return the entry for `pin_map_key`, or None when the table has no entry (fail closed)."""
    if not pin_map_key:
        return None
    return JUMPER_TABLE.get(pin_map_key)


# ---------------------------------------------------------------------------
# Rendering to display data
# ---------------------------------------------------------------------------

# The drawings show each header the way it sits on the board, with its silkscreen pin names:
#
# - Rev 0/1: JP2, JP1 and JP3 stand in a row, each as a column of three pins with 5V (JP3: D) at the
#   top. JP1 and JP2 have a square pad at the top. Source: the silkscreen legend of the Rev 0
#   board. A is the socket pin 30 net, B is
#   the socket pin 28 net, C is socket pin 3 and D is socket pin 1.
# - Rev 2.0/2.1: two pads side by side, the square pad on the right.
# - Rev 2.2 and later: the square common pad is at the top-right corner. As seen with the
#   silkscreen text upright, the pole to its left points toward the board edge (28-pin pole) and
#   the pole below it points toward the ZIF socket (24-pin pole).
#
# A jumper is drawn (═ or ║) only where the chip needs one.

_PIN = "●"
_SQUARE_PAD = "■"
_BRIDGE_ACROSS = "══"
_BRIDGE_DOWN = "║"
_INDENT = "  "
_REV01_COLUMN_WIDTH = 20

JP4_SILKSCREEN_LINE = f"JP4 silkscreen: {JP4_SILKSCREEN_RULE}"

NO_JUMPER_TEXT = "No jumper."
DOES_NOT_MATTER_TEXT = "Does not matter."
BRIDGE_FORMAT = "Bridge {common} to {pin}."
REV20_CLOSED_TEXT = "Fit the jumper (Closed)."
REV20_OPEN_TEXT = "No jumper (Open)."
POLE_28_TEXT = "Fit the jumper toward the board edge."
POLE_24_TEXT = "Fit the jumper toward the ZIF socket."
POLE_24_LABEL = "toward the ZIF socket"
POLE_28_LABEL = "toward the board edge"


@dataclass(frozen=True)
class _ThreePinHeader:
    """A Rev 0/1 three-pin header: silkscreen names from top to bottom, and the top pad shape."""

    name: str
    top: str
    common: str
    bottom: str
    top_pad: str
    top_setting: Enum
    bottom_setting: Enum


_REV01_HEADERS = (
    _ThreePinHeader("JP2", "5V", "A", "A17", _SQUARE_PAD, Jp2.VCC, Jp2.A17),
    _ThreePinHeader("JP1", "5V", "B", "A13", _SQUARE_PAD, Jp1.VCC, Jp1.A13),
    _ThreePinHeader("JP3", "D", "VPP", "C", _PIN, Jp3.PIN32, Jp3.PIN28),
)


def _rev01_instruction(header: _ThreePinHeader, setting: Enum) -> str:
    if setting is header.top_setting:
        return BRIDGE_FORMAT.format(common=header.common, pin=header.top)
    if setting is header.bottom_setting:
        return BRIDGE_FORMAT.format(common=header.common, pin=header.bottom)
    if setting in (Jp2.DOES_NOT_MATTER, Jp3.DOES_NOT_MATTER):
        return DOES_NOT_MATTER_TEXT
    return NO_JUMPER_TEXT


def _rev01_column(header: _ThreePinHeader, setting: Enum) -> list[str]:
    up = _BRIDGE_DOWN if setting is header.top_setting else " "
    down = _BRIDGE_DOWN if setting is header.bottom_setting else " "
    return [
        f"{'':4}{header.name}",
        f"{header.top:>4} {header.top_pad}",
        f"{'':5}{up}",
        f"{header.common:>4} {_PIN}",
        f"{'':5}{down}",
        f"{header.bottom:>4} {_PIN}",
        _rev01_instruction(header, setting),
    ]


def _rev01_drawing(settings: tuple[Enum, ...]) -> list[str]:
    columns = [_rev01_column(h, st) for h, st in zip(_REV01_HEADERS, settings)]
    return [
        (
            _INDENT + "".join(col[row].ljust(_REV01_COLUMN_WIDTH) for col in columns)
        ).rstrip()
        for row in range(len(columns[0]))
    ]


def _rev20_instruction(setting: Jp4Rev20) -> str:
    if setting is Jp4Rev20.CLOSED:
        return REV20_CLOSED_TEXT
    if setting is Jp4Rev20.OPEN:
        return REV20_OPEN_TEXT
    return DOES_NOT_MATTER_TEXT


def _rev20_drawing(setting: Jp4Rev20) -> list[str]:
    bridge = _BRIDGE_ACROSS if setting is Jp4Rev20.CLOSED else "  "
    return [
        _INDENT + JP4_SILKSCREEN_LINE,
        f"{_INDENT}JP4  {_PIN}{bridge}{_SQUARE_PAD}   {_rev20_instruction(setting)}",
    ]


def _rev22_instruction(setting: Jp4Rev22) -> str:
    if setting is Jp4Rev22.POLE_28:
        return POLE_28_TEXT
    if setting is Jp4Rev22.POLE_24:
        return POLE_24_TEXT
    return NO_JUMPER_TEXT


def _rev22_drawing(setting: Jp4Rev22) -> list[str]:
    across = _BRIDGE_ACROSS if setting is Jp4Rev22.POLE_28 else "  "
    down = _BRIDGE_DOWN if setting is Jp4Rev22.POLE_24 else " "
    return [
        f"{_INDENT}JP4  {_PIN}{across}{_SQUARE_PAD}  {POLE_28_LABEL}",
        f"{_INDENT}        {down}".rstrip(),
        f"{_INDENT}        {_PIN}  {POLE_24_LABEL}",
        _INDENT + _rev22_instruction(setting),
    ]


def _jumper(choices: str, setting: Enum, instruction: str) -> dict[str, str]:
    return {
        "choices": choices,
        "selected_label": setting.value,
        "instruction": instruction,
    }


def _notes(notes: tuple[Note, ...]) -> list[str]:
    return [NOTE_TEXT[note] for note in notes]


def render_blocks(entry: JumperEntry) -> dict[str, dict[str, Any]]:
    """Return the three revision blocks of one entry as display data.

    Each block is `{"jumpers": {name: {choices, selected_label, instruction}}, "drawing": [line],
    "notes": [text]}`. The drawing shows the header pins and, where the chip needs a jumper, the
    jumper.
    """
    rev01 = (entry.jp2, entry.jp1, entry.jp3)
    rev01_jumpers = {
        h.name.lower(): _jumper(
            f"{h.common} to {h.top} or {h.bottom}", st, _rev01_instruction(h, st)
        )
        for h, st in sorted(zip(_REV01_HEADERS, rev01), key=lambda pair: pair[0].name)
    }
    notes = notes_for(entry)
    return {
        REV01_KEY: {
            "jumpers": rev01_jumpers,
            "drawing": _rev01_drawing(rev01),
            "notes": _notes(notes[REV01_KEY]),
        },
        REV20_KEY: {
            "jumpers": {
                "jp4": _jumper(
                    JP4_SILKSCREEN_RULE,
                    entry.rev20_jp4,
                    _rev20_instruction(entry.rev20_jp4),
                )
            },
            "drawing": _rev20_drawing(entry.rev20_jp4),
            "notes": _notes(notes[REV20_KEY]),
        },
        REV22_KEY: {
            "jumpers": {
                "jp4": _jumper(
                    JP4_REV22_CHOICES,
                    entry.rev22_jp4,
                    _rev22_instruction(entry.rev22_jp4),
                )
            },
            "drawing": _rev22_drawing(entry.rev22_jp4),
            "notes": _notes(notes[REV22_KEY]),
        },
    }


# ---------------------------------------------------------------------------
# Structured headers, for a caller that draws the jumpers itself (the desktop UI)
# ---------------------------------------------------------------------------


class HeaderShape(Enum):
    """How the pins of a header sit on the board. `Header` explains the pin order of each."""

    COLUMN = "column"
    PAIR = "pair"
    CORNER = "corner"


@dataclass(frozen=True)
class HeaderPin:
    """One pin of a jumper header.

    `name` identifies the pin in its header. `label` is the text to show next to the pin (empty
    when the board has none). `square` is true for the square pad.
    """

    name: str
    label: str
    square: bool = False


@dataclass(frozen=True)
class Header:
    """One jumper header, as it sits on the board.

    `shape` and the order of `pins`:

    - `COLUMN` (Rev 0/1 JP2, JP1, JP3): three pins from top to bottom. The middle pin is `common`.
    - `PAIR` (Rev 2.0/2.1 JP4): two pins from left to right. A jumper joins the two.
    - `CORNER` (Rev 2.2 and later JP4): the square common pad, the pole to its left (toward the
      board edge) and the pole below it (toward the ZIF socket).

    `bridge` is the name of the pin that the jumper joins to `common`, or None when no jumper is
    fitted or the position does not matter. `instruction` is the operator text; it is empty when
    no chip is given.
    """

    name: str
    shape: HeaderShape
    pins: tuple[HeaderPin, ...]
    common: str
    bridge: str | None
    instruction: str


_REV20_LEFT = "left"
_REV20_RIGHT = "right"
_REV22_COMMON = "common"
_REV22_EDGE = "board edge"
_REV22_ZIF = "ZIF socket"


def _rev01_header(header: _ThreePinHeader, setting: Enum | None) -> Header:
    bridge = None
    if setting is header.top_setting:
        bridge = header.top
    elif setting is header.bottom_setting:
        bridge = header.bottom
    return Header(
        name=header.name,
        shape=HeaderShape.COLUMN,
        pins=(
            HeaderPin(header.top, header.top, header.top_pad == _SQUARE_PAD),
            HeaderPin(header.common, header.common),
            HeaderPin(header.bottom, header.bottom),
        ),
        common=header.common,
        bridge=bridge,
        instruction="" if setting is None else _rev01_instruction(header, setting),
    )


def _rev20_header(setting: Jp4Rev20 | None) -> Header:
    return Header(
        name="JP4",
        shape=HeaderShape.PAIR,
        pins=(HeaderPin(_REV20_LEFT, ""), HeaderPin(_REV20_RIGHT, "", square=True)),
        common=_REV20_RIGHT,
        bridge=_REV20_LEFT if setting is Jp4Rev20.CLOSED else None,
        instruction="" if setting is None else _rev20_instruction(setting),
    )


def _rev22_header(setting: Jp4Rev22 | None) -> Header:
    bridge = None
    if setting is Jp4Rev22.POLE_28:
        bridge = _REV22_EDGE
    elif setting is Jp4Rev22.POLE_24:
        bridge = _REV22_ZIF
    return Header(
        name="JP4",
        shape=HeaderShape.CORNER,
        pins=(
            HeaderPin(_REV22_COMMON, "", square=True),
            HeaderPin(_REV22_EDGE, POLE_28_LABEL),
            HeaderPin(_REV22_ZIF, POLE_24_LABEL),
        ),
        common=_REV22_COMMON,
        bridge=bridge,
        instruction="" if setting is None else _rev22_instruction(setting),
    )


def headers(family: str, entry: JumperEntry | None) -> tuple[Header, ...]:
    """Return the headers of one revision family (`REV01_KEY`, `REV20_KEY` or `REV22_KEY`).

    With `entry` None every header has no jumper and no instruction: the empty pins. The headers
    are in board order, the same order as the `render_blocks` drawing.
    """
    if family == REV01_KEY:
        settings: tuple[Enum | None, ...] = (
            (entry.jp2, entry.jp1, entry.jp3) if entry else (None, None, None)
        )
        return tuple(_rev01_header(h, st) for h, st in zip(_REV01_HEADERS, settings))
    if family == REV20_KEY:
        return (_rev20_header(entry.rev20_jp4 if entry else None),)
    if family == REV22_KEY:
        return (_rev22_header(entry.rev22_jp4 if entry else None),)
    raise ValueError(f"unknown revision family {family!r}")
