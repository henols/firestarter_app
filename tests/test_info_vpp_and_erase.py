"""Tests for the `info` VPP line (INFO-01) and the "Can be erased" line (INFO-02).

The VPP line shows only a programming VPP. On the 5 V-only protocols, `vpp_mv` is a WP-pin voltage.
The "Can be erased" line uses the same rule that sets FLAG_CAN_ERASE, so it agrees with `erase`.
"""

from __future__ import annotations

import pytest

from firestarter import flash4_erase_gate
from firestarter.constants import FLAG_CAN_ERASE
from firestarter.database import EpromDatabase
from firestarter.eprom_info import EpromConsolePresenter
from firestarter.erase_support import erase_accepted
from firestarter.ic_layout import (
    CAN_ERASE_FLASH4,
    CAN_ERASE_NOT_SUPPORTED,
    CAN_ERASE_UV_ONLY,
    CAN_ERASE_YES,
    EpromSpecBuilder,
)
from firestarter.vpp_display import shows_programming_vpp

ROW_COUNT = 748
WP_PIN_PROTOCOLS = (0x05, 0x06, 0x0D)


@pytest.fixture(scope="module")
def db() -> EpromDatabase:
    return EpromDatabase(skip_local_override=True)


@pytest.fixture(scope="module")
def rows(db: EpromDatabase) -> list[tuple[dict, dict, dict]]:
    """(raw record, mapped record, build_specifications output) for every shipped row."""
    spec_builder = EpromSpecBuilder(db)
    out = []
    for manufacturer, ics in db.proms.items():
        for ic in ics:
            mapped = db.map_chip_record(ic, manufacturer)
            spec = spec_builder.build_specifications(
                mapped, electrical_type=ic["electrical"].get("type")
            )
            assert spec is not None
            out.append((ic, mapped, spec))
    assert len(out) == ROW_COUNT
    return out


# --- INFO-01 ----------------------------------------------------------------------------------


def test_wp_pin_rows_show_no_vpp(rows: list[tuple[dict, dict, dict]]) -> None:
    wp_rows = [s for _, m, s in rows if m["protocol-id"] in WP_PIN_PROTOCOLS]
    assert len(wp_rows) == 301
    assert all("vpp_str" not in s for s in wp_rows)


def test_exact_count_of_rows_that_show_vpp(rows: list[tuple[dict, dict, dict]]) -> None:
    shown = [m for _, m, s in rows if "vpp_str" in s]
    assert len(shown) == 369
    assert {m["protocol-id"] for m in shown} == {0x07, 0x08, 0x0B, 0x10}


@pytest.mark.parametrize(
    ("name", "vpp_str"),
    [("SST28SF040", None), ("P28F010", "12.0v"), ("W27C512", "12.0v")],
)
def test_vpp_line_needs_a_vpp_pin_in_the_pin_map(
    db: EpromDatabase, name: str, vpp_str: str | None
) -> None:
    """SST28SF040 is protocol 0x10, but its pin map has no VPP pin. P28F010 has VPP on
    pin 1. W27C512 has VPP on the OE pin, which the wire drops but the pin map keeps."""
    raw, manufacturer = db.get_eprom_config(name)
    mapped = db.map_chip_record(raw, manufacturer)
    spec = EpromSpecBuilder(db).build_specifications(mapped)
    assert spec is not None
    assert spec.get("vpp_str") == vpp_str


VPP_PINS = {"vpp-pin": [1]}
NO_VPP_PINS = {"rw-pin": [31]}


@pytest.mark.parametrize(
    ("algorithm", "vpp_mv", "pins", "expected"),
    [
        (0x07, 12000, VPP_PINS, True),
        (0x0B, "25000", VPP_PINS, True),
        (0x10, 12000, VPP_PINS, True),
        (0x10, 12000, NO_VPP_PINS, False),
        (0x08, 12000, None, False),
        (0x0D, 12000, VPP_PINS, False),
        (0x05, 12000, VPP_PINS, False),
        (0x0E, 12000, VPP_PINS, False),
        (0x99, 12000, VPP_PINS, False),
        (None, 12000, VPP_PINS, False),
        (0x08, 0, VPP_PINS, False),
        (0x08, None, VPP_PINS, False),
        (0x08, "twelve", VPP_PINS, False),
    ],
)
def test_shows_programming_vpp(
    algorithm: object, vpp_mv: object, pins: object, expected: bool
) -> None:
    assert shows_programming_vpp(algorithm, vpp_mv, pins) is expected


# --- INFO-02 ----------------------------------------------------------------------------------


def test_can_erase_line_agrees_with_the_wire_flag_for_every_row(
    db: EpromDatabase, rows: list[tuple[dict, dict, dict]]
) -> None:
    for ic, mapped, spec in rows:
        wire = db.convert_to_programmer(mapped)
        flag_set = bool(wire["flags"] & FLAG_CAN_ERASE)
        assert (spec.get("can_erase_str") == CAN_ERASE_YES) is flag_set, ic[
            "part_number"
        ]


def test_flash4_rows_say_erase_needs_firmware_3_2_2(
    db: EpromDatabase, rows: list[tuple[dict, dict, dict]]
) -> None:
    flash4 = [
        s
        for _, m, s in rows
        if flash4_erase_gate.is_flash4(db.convert_to_programmer(m))
    ]
    assert len(flash4) == 27
    assert all(s["can_erase_str"] == CAN_ERASE_FLASH4 for s in flash4)


def test_uv_rows_say_uv_erase_only(rows: list[tuple[dict, dict, dict]]) -> None:
    uv = [s for ic, _, s in rows if ic["electrical"]["type"] == "UV-EPROM"]
    assert len(uv) == 32 + 166 + 106
    assert all(s["can_erase_str"] == CAN_ERASE_UV_ONLY for s in uv)


@pytest.mark.parametrize(
    ("electrical_type", "algorithm", "expected"),
    [
        ("EEPROM", 0x0D, True),
        ("Flash/EEPROM", 0x06, True),
        ("Flash/EEPROM", flash4_erase_gate.FLASH4_PROTOCOL_ID, False),
        ("UV-EPROM", 0x07, False),
        ("SRAM", 0x0E, False),
        ("", 0x0D, False),
        (None, 0x0D, False),
    ],
)
def test_erase_accepted(
    electrical_type: object, algorithm: object, expected: bool
) -> None:
    assert erase_accepted(electrical_type, algorithm) is expected


def test_an_erasable_chip_that_cannot_be_programmed_does_not_say_yes() -> None:
    """A chip that resolve_chip refuses even with --force cannot be erased
    on this shield, so info does not say Yes. The row is AT28C256 with a
    VPP above the 25V ceiling, in a database of its own (the module `db`
    fixture is shared)."""
    db = EpromDatabase(skip_local_override=True)
    chip = "AT28C256"
    raw, manufacturer = db.get_eprom_config(chip)
    assert raw is not None
    raw["electrical"]["vpp_mv"] = 30000
    eprom = db.get_eprom(chip)
    assert eprom is not None
    data = EpromConsolePresenter(db).prepare_detailed_eprom_data(
        chip, eprom, None, raw, manufacturer
    )
    assert data is not None
    assert data["can_erase_str"] == CAN_ERASE_NOT_SUPPORTED
    assert "at most 25V" in data["cannot_program"]


@pytest.mark.parametrize("chip", ["AT28BV64", "SST39VF040"])
def test_a_low_vcc_erasable_chip_says_yes(db: EpromDatabase, chip: str) -> None:
    """A 3V erasable chip can be erased with --force, so info says Yes and
    shows no "Cannot program" line."""
    eprom = db.get_eprom(chip)
    raw, manufacturer = db.get_eprom_config(chip)
    assert eprom is not None and raw is not None
    data = EpromConsolePresenter(db).prepare_detailed_eprom_data(
        chip, eprom, None, raw, manufacturer
    )
    assert data is not None
    assert data["can_erase_str"] != CAN_ERASE_NOT_SUPPORTED
    assert not data.get("cannot_program")


def test_dip24_2816_rows_say_erase_is_not_supported(
    db: EpromDatabase, rows: list[tuple[dict, dict, dict]]
) -> None:
    """The 19 DIP24_2816 rows have no erase command, so info says so."""
    dip24 = [s for ic, _, s in rows if ic["pinout"] == "DIP24_2816"]
    assert len(dip24) == 19
    assert all(s["can_erase_str"] == CAN_ERASE_NOT_SUPPORTED for s in dip24)


@pytest.mark.parametrize(
    ("pinout_key", "expected"),
    [("DIP24_2816", False), ("DIP28_28C256", True), (None, True)],
)
def test_erase_accepted_excludes_only_the_dip24_2816_pin_map(
    pinout_key: object, expected: bool
) -> None:
    assert erase_accepted("EEPROM", 0x0D, pinout_key) is expected


def test_supported_erasable_chip_says_yes(db: EpromDatabase) -> None:
    eprom = db.get_eprom("AT28C256")
    raw, manufacturer = db.get_eprom_config("AT28C256")
    data = EpromConsolePresenter(db).prepare_detailed_eprom_data(
        "AT28C256", eprom, None, raw, manufacturer
    )
    assert data is not None
    assert data["can_erase_str"] == CAN_ERASE_YES
