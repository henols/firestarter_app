"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The pin map of each chip database row against the DIP pinout of its datasheet.

tests/golden/datasheet_pinouts.json holds the DIP pinout of each part as its
datasheet draws it, and the chip names that the pinout covers. The meta
repository generates it from tools/pinmap/pinouts.toml. For each pinout, the
test takes every database row that one of its chip names selects, and checks
the package, each address line, /WE or /PGM, VPP and each line that the row
holds high against the pin that the datasheet gives (pinout_check.check).

Rows that give the same pinout key and the same bus give one result.

A difference at a pin that the shield cannot serve (a fixed socket net that
is not the function of the pin, or a supply that the shield does not have) is
a limit of the shield, not of the row: the test warns, and names the shield
issue of the pinout. Any other difference fails the test.

KNOWN_FINDINGS marks the pinouts whose rows differ from the datasheet now, as
strict expected failures: a fix of the row makes the test pass, and the strict
mark then fails until the entry is removed.
"""

from __future__ import annotations

import warnings

import pytest

from . import pinout_check
from .pinout_check import Findings, Pinout, Row
from .plan_corpus import REAL_DB

SOCKET, PINOUTS = pinout_check.load_golden()

KNOWN_FINDINGS: dict[str, str] = {
    "FM1208": "the DIP24_6116 row puts A9 on the D/NV pin 22 and A10 on the NC pin 19",
    "M48T129Y": "the DIP32_SRAM_CS2 row holds the open-drain IRQ/FT pin 30 high",
    "M48Z129Y": "the DIP32_SRAM_CS2 row holds the open-drain BL pin 30 high",
}


def _rows(pinout: Pinout) -> dict[tuple[str, Row], list[str]]:
    """Each distinct (pinout key, Row) of the rows that the chip names of the
    pinout select, with the qualified names of those rows."""
    rows: dict[tuple[str, Row], list[str]] = {}
    for chip in pinout.chips:
        for ic, manufacturer in REAL_DB.find_chip_configs(chip):
            data = REAL_DB._map_data(ic, manufacturer)
            if not data.get("bus-config"):
                continue
            key = (data["pin-map"], pinout_check.row_of(data))
            name = REAL_DB.qualified_chip_name(chip, ic, manufacturer)
            names = rows.setdefault(key, [])
            if name not in names:
                names.append(name)
    return rows


def _params() -> list:
    params = []
    for pinout in PINOUTS:
        if not pinout.chips:
            continue
        marks = []
        if pinout.id in KNOWN_FINDINGS:
            marks.append(
                pytest.mark.xfail(strict=True, reason=KNOWN_FINDINGS[pinout.id])
            )
        params.append(pytest.param(pinout, id=pinout.id, marks=marks))
    return params


@pytest.mark.parametrize("pinout", _params())
def test_pin_map_matches_the_datasheet(pinout: Pinout) -> None:
    rows = _rows(pinout)
    assert rows, f"{pinout.id}: no chip name selects a row with a bus config"
    failures = []
    hardware = []
    for (key, row), names in rows.items():
        found = pinout_check.check(SOCKET, pinout, row)
        label = f"{', '.join(names)} ({key})"
        if found.firmware:
            failures.append(f"{label}: {'; '.join(found.firmware)}")
        if found.hardware:
            hardware.append(f"{label}: {'; '.join(found.hardware)}")
    message = "\n".join(failures)
    if hardware:
        assert pinout.hardware_issue, (
            f"{pinout.cite}: differences at pins the shield cannot serve, and the pinout "
            "names no shield issue (hardware_issue):\n" + "\n".join(hardware)
        )
        warnings.warn(
            f"{pinout.cite} (henols/firestarter{pinout.hardware_issue}, HARDWARE): "
            + "\n".join(hardware),
            stacklevel=1,
        )
    assert not failures, f"{pinout.cite}:\n{message}"


def test_each_chip_name_selects_a_row() -> None:
    stale = [
        f"{pinout.id}: {chip}"
        for pinout in PINOUTS
        for chip in pinout.chips
        if not REAL_DB.find_chip_configs(chip)
    ]
    assert not stale, "chip names that select no database row:\n" + "\n".join(stale)


def test_each_known_finding_names_a_pinout() -> None:
    ids = {pinout.id for pinout in PINOUTS if pinout.chips}
    assert set(KNOWN_FINDINGS) <= ids


# The rule tests use a 28-pin 27C256-class pinout and the row the shield
# gives it: A0..A14 on the socket lines of their pins, no rw line, VPP on
# pin 1 (line 15), nothing held high.
_DIP28 = Pinout(
    id="TEST",
    cite="test",
    pins=(
        "VPP",
        "A12",
        "A7",
        "A6",
        "A5",
        "A4",
        "A3",
        "A2",
        "A1",
        "A0",
        "DQ0",
        "DQ1",
        "DQ2",
        "GND",
        "DQ3",
        "DQ4",
        "DQ5",
        "DQ6",
        "DQ7",
        "CE",
        "A10",
        "OE",
        "A11",
        "A9",
        "A8",
        "A13",
        "A14",
        "VCC",
    ),  # fmt: skip
    window=0,
    hardware_issue=None,
    chips=(),
)
_LINES = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14)
_ROW = Row(
    pins=28,
    size=0x8000,
    address_lines=_LINES,
    rw_line=0xFF,
    vpp_line=15,
    static_high_mask=0,
)


def _check(pinout: Pinout = _DIP28, **row) -> Findings:
    fields = {**_ROW.__dict__, **row}
    return pinout_check.check(SOCKET, pinout, Row(**fields))


def test_the_matching_row_has_no_finding() -> None:
    assert _check() == Findings()


def test_another_package_is_one_finding() -> None:
    assert _check(pins=32).firmware == ["package: datasheet DIP28, row DIP32"]


def test_swapped_address_lines_fail() -> None:
    lines = list(_LINES)
    lines[13], lines[14] = lines[14], lines[13]
    found = _check(address_lines=tuple(lines))
    assert found.firmware == [
        "pin 27 (socket 29, line 14): datasheet A14, row A13",
        "pin 26 (socket 28, line 13): datasheet A13, row A14",
    ]
    assert found.hardware == []


def test_too_few_address_lines_fail() -> None:
    found = _check(address_lines=_LINES[:14])
    assert "row: 14 address lines for 32768 bytes" in found.firmware
    assert (
        "pin 27 (socket 29, line 14): datasheet A14, row no address line (the row maps A0-A13)"
        in (found.firmware)
    )


def test_a_window_reduces_the_address_lines() -> None:
    windowed = Pinout(**{**_DIP28.__dict__, "window": 0x4000})
    found = _check(windowed, address_lines=_LINES[:14])
    assert "row: 14 address lines for 32768 bytes" not in found.firmware


def test_a_wrong_vpp_line_fails() -> None:
    found = _check(vpp_line=0xFF)
    assert found.firmware == [
        "pin 1 (socket 3, line 15): datasheet VPP, row not the vpp line"
    ]


def test_a_line_held_high_on_an_address_pin_fails() -> None:
    found = _check(static_high_mask=1 << 14)
    assert found.firmware == [
        "pin 27 (socket 29, line 14): datasheet A14, row held high"
    ]


def test_a_select_input_must_be_held_high() -> None:
    pins = list(_DIP28.pins)
    pins[26] = "CS2"
    cs2 = Pinout(**{**_DIP28.__dict__, "pins": tuple(pins)})
    found = _check(cs2, address_lines=_LINES[:14], size=0x4000)
    assert found.firmware == [
        "pin 27 (socket 29, line 14): datasheet CS2, row not held high"
    ]
    assert _check(
        cs2, address_lines=_LINES[:14], size=0x4000, static_high_mask=1 << 14
    ) == (Findings())


def test_a_pin_on_a_fixed_net_is_a_hardware_finding() -> None:
    pins = list(_DIP28.pins)
    pins[21] = "VBB"
    vbb = Pinout(**{**_DIP28.__dict__, "pins": tuple(pins)})
    found = _check(vbb)
    assert found.firmware == []
    assert found.hardware == ["pin 22 (socket 24): datasheet VBB, row socket net OE"]


def test_the_rw_line_on_an_address_pin_fails() -> None:
    found = _check(rw_line=13)
    assert found.firmware == [
        "pin 26 (socket 28, line 13): datasheet A13, row rw (/WE or /PGM)"
    ]


def test_a_write_enable_must_be_the_rw_line_or_held_high() -> None:
    pins = list(_DIP28.pins)
    pins[26] = "WE"
    we = Pinout(**{**_DIP28.__dict__, "pins": tuple(pins)})
    found = _check(we, address_lines=_LINES[:14], size=0x4000)
    assert found.firmware == [
        "pin 27 (socket 29, line 14): datasheet WE, row not the rw line and not held high"
    ]
    assert _check(we, address_lines=_LINES[:14], size=0x4000, rw_line=14) == (
        Findings()
    )
