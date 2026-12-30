"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

chip_resolver unit tests.
Refusals are calculated from the chip facts only (tools/DECODE-NOTES.md §14).

Tests use EpromDatabase(skip_local_override=True) to pin against the packaged
chip_database.json only, ignoring ~/.firestarter/database.json.

MANDATORY: every data-asserting test constructs
EpromDatabase(skip_local_override=True). Bare EpromDatabase() in tests that
assert specific chip data is forbidden — it would merge
~/.firestarter/database.json if present, causing CI/bench divergence.
"""

import copy
import logging
from unittest.mock import patch

import pytest

from firestarter.chip_resolver import resolve_chip
from firestarter.command_frame import VPP_MAX_MV
from firestarter.database import ROM_OE, EpromDatabase, pin_conversions
from firestarter.exceptions import ChipNotFoundError, ChipNotImplementedError

from .conftest import UNDRIVABLE_PIN_TEST_CHIP, undrivable_pin_db


@pytest.fixture
def db():
    """Database pinned to the packaged chip_database.json (no local override)."""
    return EpromDatabase(skip_local_override=True)


def test_resolve_chip_hit_returns_dict(db):
    """A known chip resolves to its programmer-config dict (W27C512 = 64KB)."""
    result = resolve_chip("W27C512", db=db)
    assert result["memory-size"] == 65536


def test_resolve_chip_hit_has_required_programmer_keys(db):
    """The resolved dict carries the keys the firmware command builders expect."""
    result = resolve_chip("W27C512", db=db)
    for key in ("memory-size", "algorithm", "pin-count", "vpp_mv", "flags"):
        assert key in result, f"Missing required key: {key}"


def test_resolve_chip_miss_raises(db):
    """An unknown chip name raises ChipNotFoundError."""
    with pytest.raises(ChipNotFoundError):
        resolve_chip("NOTACHIP_XYZ_DOESNOTEXIST", db=db)


def test_resolve_chip_conversion_correctness(db):
    """resolve_chip is the round-trip identity of get_eprom + convert_to_programmer."""
    expected = db.convert_to_programmer(db.get_eprom("W27C512"))
    assert resolve_chip("W27C512", db=db) == expected


def test_resolve_chip_low_vcc_raises_not_implemented(db):
    """AM27LV010 is a 3.3V part. The shield supplies 5V, so without --force the
    chip is refused before any wire dict is built."""
    with pytest.raises(ChipNotImplementedError, match="shield supplies 5V"):
        resolve_chip("AM27LV010", db=db)


def test_resolve_chip_25v_chip_resolves(db):
    """M2716 needs 25V VPP, which is the shield ceiling: it resolves."""
    # INTEL's M2716 row: the bare name also names the SGS-THOMSON and ST rows.
    result = resolve_chip("M2716@INTEL", db=db)
    assert result.get("memory-size", 0) > 0
    # 25V chips dispatch to configure_eprom via protocol 0x0B (EPROM_LEGACY).
    assert result.get("vpp_mv") == 25000
    assert result.get("algorithm") == 11


def test_resolve_chip_refuses_vpp_above_the_shield_ceiling(db):
    """A VPP above VPP_MAX_MV (25V) cannot be made by the shield."""
    raw, _ = db.get_eprom_config("M2716@INTEL")
    raw["electrical"]["vpp_mv"] = VPP_MAX_MV + 1000
    with patch.object(db, "convert_to_programmer") as mock_convert:
        with pytest.raises(ChipNotImplementedError, match="at most 25V"):
            resolve_chip("M2716@INTEL", db=db)
        mock_convert.assert_not_called()


def test_resolve_chip_vpp_refusal_is_not_lifted_by_force(db):
    raw, _ = db.get_eprom_config("M2716@INTEL")
    raw["electrical"]["vpp_mv"] = 26000
    with pytest.raises(ChipNotImplementedError, match="needs VPP 26V"):
        resolve_chip("M2716@INTEL", db=db, force=True)


def test_resolve_chip_undrivable_ce_pin_raises_not_implemented():
    """A row whose pin map puts CE on a pin the shield does not drive as CE is
    refused. The synthetic row is a copy of a real 27C301-layout row."""
    with pytest.raises(ChipNotImplementedError, match="The chip is not supported."):
        resolve_chip(UNDRIVABLE_PIN_TEST_CHIP, db=undrivable_pin_db())


def test_the_27c301_rows_are_refused_even_with_force(db):
    """MBM27C1000 uses the 27C301 layout: CE on pin 2, which the shield drives
    as an address line. --force does not lift a refusal of this kind."""
    with pytest.raises(ChipNotImplementedError, match="chip pins \\[2\\]"):
        resolve_chip("MBM27C1000", db=db, force=True)


def test_the_promoted_dip24_2816_rows_resolve(db):
    """AT28C04 and AT28C16 resolve on 0x0D."""
    for chip in ("AT28C04", "AT28C16", "28C16A", "UPD28C04"):
        wire = resolve_chip(chip, db=db)
        assert wire["algorithm"] == 0x0D
        assert wire["page-size"] == 1


def test_resolve_chip_not_found_still_raises_chip_not_found(db):
    """A missing chip name raises ChipNotFoundError, not ChipNotImplementedError."""
    with pytest.raises(ChipNotFoundError):
        resolve_chip("NOTACHIP_XYZ_DOESNOTEXIST", db=db)


def test_resolve_chip_refusal_fires_before_convert_to_programmer(db):
    """No wire dict is produced when resolve_chip refuses a low-VCC chip."""
    with patch.object(db, "convert_to_programmer") as mock_convert:
        with pytest.raises(ChipNotImplementedError):
            resolve_chip("AM27LV010", db=db)
        mock_convert.assert_not_called()


@pytest.mark.parametrize(
    "broken_programming",
    [
        {},  # algorithm key absent entirely
        {"algorithm": 0},  # algorithm present but unusable (0)
    ],
)
def test_resolve_chip_refuses_missing_algorithm_before_convert_to_programmer(
    db, broken_programming
):
    """An algorithm-less entry raises ChipNotImplementedError with
    convert_to_programmer never called (no wire dict, no serial byte)."""
    broken_raw_config = {"programming": broken_programming}
    with patch.object(
        db, "get_eprom_config", return_value=(broken_raw_config, "TESTMFG")
    ):
        with patch.object(db, "convert_to_programmer") as mock_convert:
            with pytest.raises(ChipNotImplementedError):
                resolve_chip("BROKEN_OVERRIDE_CHIP", db=db, force=True)
            mock_convert.assert_not_called()


def test_the_27011_rows_are_refused(db):
    """The 27011 is page-addressed: 128 KB through 14 address lines. Reading it
    would repeat the first 16 KB eight times. The pin
    map is narrower than the chip, so resolve_chip refuses it."""
    for name in ("AT27C011", "D27011", "D27C011"):
        with pytest.raises(
            ChipNotImplementedError, match="its pin map has 14 address lines"
        ):
            resolve_chip(name, db, force=True)


@pytest.mark.parametrize("name", ["2532", "MBM27C1000"])
def test_resolve_chip_refuses_a_ce_or_oe_pin_the_shield_does_not_drive(db, name):
    """2532 has CE on pin 20 where the 2716 layout has it on pin 18, and the
    27C301 layout has CE on pin 2. The shield drives CE and OE on fixed pins."""
    with pytest.raises(ChipNotImplementedError, match="The chip is not supported."):
        resolve_chip(name, db)


def test_resolve_chip_refuses_an_address_line_on_a_ce_or_oe_driver_pin(db):
    """An override pin map that puts an address line on the shield's OE driver
    pin is refused: the firmware cannot drive that line as an address."""
    pins = copy.deepcopy(db.pin_maps["DIP32_STD"]["pins"])
    oe_pin = next(p for p, line in pin_conversions[32].items() if line == ROM_OE)
    pins["address-bus-pins"][16] = oe_pin
    db.pin_maps["TEST_A16_ON_OE"] = {"pins": pins}
    raw, _ = db.get_eprom_config("AM27C010")
    raw["pinout"] = "TEST_A16_ON_OE"
    with pytest.raises(ChipNotImplementedError, match="drives as CE or OE"):
        resolve_chip("AM27C010", db)


def test_the_sst28_5v_row_resolves(db):
    """SST28SF040 is a 5V 0x10 row. Socket pin 1 is A18 on it; whether JP5 puts
    12V there is a jumper the host cannot see, so the host does not refuse it.
    The pin map has no VPP pin, so the row sends vpp_mv 0 and the firmware
    refuses a write or an erase that needs VPP."""
    data = resolve_chip("SST28SF040", db)
    assert data["algorithm"] == 0x10
    assert data["vpp_mv"] == 0


@pytest.mark.parametrize("name", ["SST28LF040", "SST28VF040"])
def test_the_3v_sst28_rows_are_refused_on_vcc(db, name):
    with pytest.raises(ChipNotImplementedError, match="operating VCC is 3.3V"):
        resolve_chip(name, db)


@pytest.mark.parametrize(
    ("name", "vcc"),
    [("SST39VF040", "3V"), ("AT28LV64", "3.3V"), ("DS1230W(RW3.3V)", "3.3V")],
)
def test_a_3v_part_is_refused(db, name, vcc):
    """The shield supplies 5V. A part whose VPP byte names a lower VCC is
    refused, and the refusal names the voltage and --force."""
    with pytest.raises(ChipNotImplementedError) as exc:
        resolve_chip(name, db)
    assert f"operating VCC is {vcc}, but the shield supplies 5V" in str(exc.value)
    assert "--force" in str(exc.value)


@pytest.mark.parametrize("name", ["SST39VF040", "AT28LV64", "DS1230W(RW3.3V)"])
def test_a_3v_part_resolves_with_force_and_warns(db, name, caplog):
    with caplog.at_level(logging.WARNING, logger="Firestarter"):
        data = resolve_chip(name, db, force=True)
    assert data["memory-size"] > 0
    assert "above the chip's rating" in caplog.text


_ST_LOW_VCC_NAMES = [
    "M27V101",
    "M27W101",
    "M27V201",
    "M27W201",
    "M27V401",
    "M27W401",
    "M27V101@SGS-THOMSON",
    "M27V201@SGS-THOMSON",
    "M27W201@SGS-THOMSON",
    "M27V401@SGS-THOMSON",
]


@pytest.mark.parametrize("name", _ST_LOW_VCC_NAMES)
def test_the_st_low_voltage_eproms_are_refused_on_vcc(db, name):
    """The M27V and M27W datasheets give a read VCC of 3.3V or 2.7V to 3.6V.
    They have rows of their own, apart from the 5V M27C parts."""
    with pytest.raises(ChipNotImplementedError) as exc:
        resolve_chip(name, db)
    assert "operating VCC is 3.3V, but the shield supplies 5V" in str(exc.value)
    assert "--force" in str(exc.value)


@pytest.mark.parametrize("name", _ST_LOW_VCC_NAMES)
def test_the_st_low_voltage_eproms_program_as_their_5v_part(db, name, caplog):
    """The datasheets give the PRESTO II algorithm and the signature of the
    M27C part, so only the read VCC differs from the 5V row."""
    part, _, mfg = name.partition("@")
    parent = "M27C" + {"1": "1001", "2": "2001", "4": "4001"}[part[4]]
    if mfg:
        parent = f"{parent}@{mfg}"
    with caplog.at_level(logging.WARNING, logger="Firestarter"):
        low = resolve_chip(name, db, force=True)
    assert "above the chip's rating" in caplog.text
    high = resolve_chip(parent, db)
    assert low == high


@pytest.mark.parametrize("name", ["M27C1001", "M27C2001", "M27C4001"])
@pytest.mark.parametrize("mfg", ["ST", "SGS-THOMSON"])
def test_the_st_5v_eproms_resolve_without_force(db, name, mfg):
    raw, _ = db.get_eprom_config(f"{name}@{mfg}")
    assert raw["part_number"] == name
    assert raw["electrical"]["vcc_mv"] == 5000
    assert resolve_chip(f"{name}@{mfg}", db)["algorithm"] == 0x08


def test_a_5v_part_does_not_warn_with_force(db, caplog):
    with caplog.at_level(logging.WARNING, logger="Firestarter"):
        resolve_chip("W27C512", db, force=True)
    assert "rating" not in caplog.text


def test_a_5v_class_vpp_byte_vcc_resolves(db):
    """AT29C040's VPP byte names 4.75V, a 5V-class value: the row resolves."""
    raw, _ = db.get_eprom_config("AT29C040")
    assert raw["electrical"]["vcc_mv"] == 5000
    assert resolve_chip("AT29C040", db)["algorithm"] == 0x05


def test_a_wide_voltage_part_with_a_datasheet_override_resolves(db):
    """FM16W08's VPP byte names 3.3V but the datasheet range is 2.7-5.5V, so a
    cited override sets vcc_mv to the 5V rail and the row resolves."""
    raw, _ = db.get_eprom_config("FM16W08")
    assert raw["electrical"]["vcc_mv"] == 5000
    resolve_chip("FM16W08", db)


def test_the_vcc_refusal_is_exactly_the_rows_below_4500_mv(db):
    """With force, no row is refused on VCC. Without force, a row is refused
    on VCC exactly when its vcc_mv is below 4.5V."""
    checked = 0
    for mfg, chips in db.proms.items():
        for chip in chips:
            low_vcc = 0 < chip["electrical"]["vcc_mv"] < 4500
            name = db.qualified_chip_name(chip["part_number"].split(",")[0], chip, mfg)
            for force in (False, True):
                try:
                    resolve_chip(name, db, force=force)
                    refused = False
                except ChipNotImplementedError as exc:
                    refused = "shield supplies 5V" in str(exc)
                assert refused == (low_vcc and not force), (name, force)
            checked += 1
    assert checked


def test_resolve_chip_accepts_an_18_line_intel_28f_chip(db):
    data = resolve_chip("P28F020", db)
    assert data["algorithm"] == 0x10
    assert len(data["bus-config"]["bus"]) == 18


def test_every_intel_28f_chip_with_a_vpp_pin_drives_we_on_pin_31(db):
    """The 0x10 handler writes commands with WE low and polls the status
    register with WE high. Without an rw line, pin 31 stays low for every
    read, so each 0x10 row with a VPP pin must send pin 31 as its rw line and
    pin 1 as its VPP line."""
    rows = [
        (mfg, chip)
        for mfg, chips in db.proms.items()
        for chip in chips
        if chip["programming"]["algorithm"] == 0x10 and chip["electrical"].get("vpp_mv")
    ]
    assert rows
    for mfg, chip in rows:
        name = f"{chip['part_number'].split(',')[0]}@{mfg}"
        bus_config = resolve_chip(name, db)["bus-config"]
        assert bus_config["rw-pin"] == pin_conversions[32][31], name
        assert bus_config["vpp-pin"] == pin_conversions[32][1], name
        assert bus_config["rw-pin"] not in bus_config["bus"], name


def test_resolve_chip_accepts_a_bus_that_covers_the_chip(db):
    assert len(resolve_chip("AM27C010", db)["bus-config"]["bus"]) == 17


def test_list_has_no_status_marker(db, caplog):
    from firestarter.eprom_info import print_eprom_list_table

    rows = [r for r in db.get_eproms() if r["name"].startswith("SST28SF040")]
    assert rows
    spec = type("S", (), {"db": db, "resolve_type_label": lambda *a: "Flash"})()
    with caplog.at_level(logging.INFO):
        print_eprom_list_table(rows, spec)
    assert "[RO]" not in caplog.text
