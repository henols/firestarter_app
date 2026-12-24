"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The check of a chip database row against the DIP pinout of its datasheet.

The datasheet pinouts and the socket of the shield come from
tests/golden/datasheet_pinouts.json. The meta repository generates that file
from tools/pinmap/pinouts.toml (tools/pinmap/sync_pinouts.sh), with the
header that the firmware datasheet suites wire their models with.

A pin name holds one or more tokens joined by "/", as the datasheet prints
the pin (for example "OE/VPP" or "CE/PGM"):
  A<n>   address input n          DQ<n>  data I/O n
  CE     the active-low chip enable (also /CS, /CS1, /E)
  OE     the active-low output enable (also /G)
  PD     the TI power-down input (PD/PGM of the TMS2516): high powers the
         part down, so it selects the part as /CE does (TMS2516.pdf p.2)
  CS     the TI /CS of the TMS2516: VIH disables the outputs, as /OE does
         (TMS2516.pdf p.2 mode table, "Output Disable")
  WE     the active-low write enable (also /W, /RW)
  PGM    the active-low program input of an EPROM (also /P)
  VPP    the program voltage input
  CS2    an active-high chip select (also CE2, E2)
  RESET  the active-low reset (RESET#, /RP of a NOR part)
  RP     the active-low power-down input of an Intel flash (RP#, PWD)
  VCC    the supply (also VDD when it is the only supply), GND (also VSS),
         NC, DU (do not use)
  Other tokens (RDY, BUSY, IRQ, FT, VBB, VDD, ...) as the datasheet names
  them. The check does not drive them. VBB and VDD (when the part has a VCC
  too) are supplies that the shield does not have.

A part sits at the bottom of the 32-pin socket: pin n of a part with `pins`
pins is socket pin n + (32 - pins) / 2.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

from firestarter import command_codec, command_frame

GOLDEN = Path(__file__).resolve().parent / "golden" / "datasheet_pinouts.json"
NO_LINE = 0xFF
ADDRESS_LINES = 24
SOCKET_PINS = 32

_MAY_BE_HIGH = ("VCC", "RESET", "RP", "CS2", "CE2", "WE", "PGM", "VPP", "NC", "DU")
_MUST_BE_HIGH = ("RESET", "RP", "CS2", "CE2")


@dataclass(frozen=True)
class Socket:
    """The socket of the shield. line[s] and net[s] for socket pin s (1..32)."""

    line: tuple[int, ...]
    net: dict[int, str]

    def socket_pin(self, pin: int, pins: int) -> int:
        return pin + (SOCKET_PINS - pins) // 2

    def pin_of_line(self, line: int, pins: int) -> int:
        """The DIP pin of a part with `pins` pins on bus line `line`, or 0."""
        offset = (SOCKET_PINS - pins) // 2
        for s in range(offset + 1, SOCKET_PINS - offset + 1):
            if self.line[s] == line:
                return s - offset
        return 0


@dataclass(frozen=True)
class Pinout:
    id: str
    cite: str
    pins: tuple[str, ...]
    window: int
    hardware_issue: str | None
    chips: tuple[str, ...]


@dataclass(frozen=True)
class Row:
    """The facts of a row that the check uses: the package, the size and the
    bus fields as the host puts them in the command frame."""

    pins: int
    size: int
    address_lines: tuple[int, ...]
    rw_line: int
    vpp_line: int
    static_high_mask: int


@dataclass
class Findings:
    firmware: list[str] = field(default_factory=list)
    hardware: list[str] = field(default_factory=list)


def load_golden(path: Path = GOLDEN) -> tuple[Socket, list[Pinout]]:
    data = json.loads(path.read_text(encoding="ascii"))
    lines = [NO_LINE] + [NO_LINE if v < 0 else v for v in data["socket"]["line"]]
    socket = Socket(
        line=tuple(lines),
        net={int(k): v for k, v in data["socket"]["net"].items()},
    )
    pinouts = [
        Pinout(
            id=p["id"],
            cite=p["cite"],
            pins=tuple(p["pins"]),
            window=p["window"],
            hardware_issue=p["hardware_issue"],
            chips=tuple(p["chips"]),
        )
        for p in data["pinouts"]
    ]
    return socket, pinouts


def row_of(data: dict) -> Row:
    """The Row of a mapped database row (EpromDatabase._map_data), with the
    bus fields that command_codec encodes from its bus config."""
    bus_config = data["bus-config"]
    fields = {}
    for name, key, fmt, _count, is_bus in command_frame.MEMORY_FIELDS:
        if is_bus:
            fields[name] = command_codec._memory_field(name, key, fmt, {}, bus_config)
    lines = tuple(
        line for line in fields["address_lines"] if line != command_frame.LINE_ABSENT
    )
    (rw_line,) = struct.unpack(">B", fields["rw_line"])
    (vpp_line,) = struct.unpack(">B", fields["vpp_line"])
    (mask,) = struct.unpack(">I", fields["static_high_mask"])
    return Row(data["pin-count"], data["memory-size"], lines, rw_line, vpp_line, mask)


def has_token(name: str, token: str) -> bool:
    return token in name.split("/")


def numbered_token(name: str, prefix: str) -> int:
    """The number n of a token "<prefix><n>" in the pin name, or -1."""
    for token in name.split("/"):
        rest = token[len(prefix) :]
        if len(token) > len(prefix) and token.startswith(prefix) and rest.isdigit():
            return int(rest)
    return -1


def address_bit(name: str) -> int:
    return numbered_token(name, "A")


def on_net(name: str, net: str) -> bool:
    """The tokens that a pin on a fixed net can have: the /CE net also takes
    the TI PD, and the /OE net the TI CS."""
    if net == "CE":
        return has_token(name, "CE") or has_token(name, "PD")
    if net == "OE":
        return has_token(name, "OE") or has_token(name, "CS")
    return has_token(name, net)


def shield_cannot_serve(socket: Socket, name: str, s: int) -> bool:
    """True when no row can serve the pin as the datasheet names it: the pin
    sits on a fixed net of the socket that is not its function, or it is a
    supply that the shield does not have (VBB, or VDD next to VCC)."""
    net = socket.net.get(s)
    if net and not on_net(name, net):
        return True
    return has_token(name, "VBB") or (
        has_token(name, "VDD") and not has_token(name, "VCC")
    )


def vcc_socket(pins: int) -> int:
    """The socket pin of the VCC pin of a part: socket 32, or the switched VCC
    net of a 28-pin (socket 30) or a 24-pin part (socket 28)."""
    return {28: 30, 24: 28}.get(pins, 32)


def check(socket: Socket, pinout: Pinout, row: Row) -> Findings:
    """Each difference between a row and the datasheet pinout, as
    "pin N (socket S, line L): datasheet X, row Y". A difference at a pin
    that no row can serve goes to `hardware`, the others to `firmware`."""
    found = Findings()
    pins = row.pins
    if pins != len(pinout.pins):
        found.firmware.append(
            f"package: datasheet DIP{len(pinout.pins)}, row DIP{pins}"
        )
        return found

    def name(n: int) -> str:
        return pinout.pins[n - 1] if 1 <= n <= len(pinout.pins) else "?"

    def line_of_pin(n: int) -> int:
        return socket.line[socket.socket_pin(n, pins)] if n else NO_LINE

    def bad(n: int, use: str) -> None:
        s = socket.socket_pin(n, pins)
        if socket.line[s] != NO_LINE:
            text = f"pin {n} (socket {s}, line {socket.line[s]}): datasheet {name(n)}, row {use}"
        else:
            text = f"pin {n} (socket {s}): datasheet {name(n)}, row {use}"
        if n and shield_cannot_serve(socket, name(n), s):
            found.hardware.append(text)
        else:
            found.firmware.append(text)

    def held_high(line: int) -> bool:
        return line != NO_LINE and bool((row.static_high_mask >> line) & 1)

    mapped = len(row.address_lines)
    for bit, line in enumerate(row.address_lines):
        n = socket.pin_of_line(line, pins)
        if n == 0:
            found.firmware.append(
                f"row A{bit} on line {line}: no pin of a DIP{pins} part"
            )
        elif address_bit(name(n)) != bit:
            bad(n, f"A{bit}")
    reach = pinout.window if pinout.window and pinout.window < row.size else row.size
    bits = 0
    while bits < 32 and (1 << bits) < reach:
        bits += 1
    if mapped < bits:
        found.firmware.append(f"row: {mapped} address lines for {row.size} bytes")
    for n in range(1, pins + 1):
        if address_bit(name(n)) >= mapped:
            bad(n, f"no address line (the row maps A0-A{mapped - 1})")

    for n in range(1, pins + 1):
        net = socket.net.get(socket.socket_pin(n, pins))
        if net and not on_net(name(n), net):
            bad(n, f"socket net {net}")
    vcc = vcc_socket(pins) - (SOCKET_PINS - pins) // 2
    if not has_token(name(vcc), "VCC"):
        bad(vcc, f"VCC (the socket VCC of a DIP{pins} part)")

    if row.rw_line != NO_LINE:
        n = socket.pin_of_line(row.rw_line, pins)
        if n == 0 or not (has_token(name(n), "WE") or has_token(name(n), "PGM")):
            bad(n, "rw (/WE or /PGM)")
    for n in range(1, pins + 1):
        line = line_of_pin(n)
        if (
            line != NO_LINE
            and (has_token(name(n), "WE") or has_token(name(n), "PGM"))
            and row.rw_line != line
            and not held_high(line)
        ):
            bad(n, "not the rw line and not held high")

    if row.vpp_line != NO_LINE:
        n = socket.pin_of_line(row.vpp_line, pins)
        if n == 0 or not has_token(name(n), "VPP"):
            bad(n, "vpp")
    for n in range(1, pins + 1):
        line = line_of_pin(n)
        if line != NO_LINE and has_token(name(n), "VPP") and row.vpp_line != line:
            bad(n, "not the vpp line")

    for line in range(32):
        if not held_high(line):
            continue
        n = socket.pin_of_line(line, pins)
        if not (n and any(has_token(name(n), t) for t in _MAY_BE_HIGH)):
            if n:
                bad(n, "held high")
            else:
                found.firmware.append(
                    f"row holds line {line} high: no pin of a DIP{pins} part"
                )
    for n in range(1, pins + 1):
        line = line_of_pin(n)
        for token in _MUST_BE_HIGH:
            if (
                has_token(name(n), token)
                and line != NO_LINE
                and not held_high(line)
                and row.rw_line != line
                and row.vpp_line != line
            ):
                bad(n, "not held high")
    return found
