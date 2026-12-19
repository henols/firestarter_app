"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Phase 39 Wave 1 — chip_resolver unit tests (DATA-01).
Phase 66 Plan 05 — runtime-boundary tests for the support_status guard (D-12).

Tests use EpromDatabase(skip_local_override=True) to pin against the packaged
chip_database.json only, ignoring ~/.firestarter/database.json.

MANDATORY: every data-asserting test constructs
EpromDatabase(skip_local_override=True). Bare EpromDatabase() in tests that
assert specific chip data is forbidden — it would merge
~/.firestarter/database.json if present, causing CI/bench divergence.
"""

import copy
from unittest.mock import patch

import pytest

from firestarter.chip_resolver import resolve_chip
from firestarter.database import EpromDatabase, pin_conversions
from firestarter.exceptions import ChipNotFoundError, ChipNotImplementedError

from .conftest import ADAPTER_REQUIRED_TEST_CHIP, adapter_required_db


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


def test_resolve_chip_non_supported_raises_not_implemented(db):
    """AM27LV010 (protocol-not-implemented, 3.3V) must raise ChipNotImplementedError.

    The host guard fires before convert_to_programmer builds any wire dict, so the
    unimplemented firmware handler is never reached. Re-anchored from M2716 in
    Phase 79: M2716 graduated to 'supported' (NMOS-02), so the 'vpp-exceeds-max'
    category is now empty — AM27LV010 is the still-non-supported exemplar.
    """
    with pytest.raises(ChipNotImplementedError):
        resolve_chip("AM27LV010", db=db)


def test_resolve_chip_nmos_graduated_resolves(db):
    """Phase 79 (NMOS-02/03 host path): M2716 resolves with NO exception after the
    25V ceiling raise graduated it to 'supported'.

    Non-vacuous positive control for the graduation — this test FAILS on the
    pre-Phase-79 DB (M2716 was 'vpp-exceeds-max' and raised ChipNotImplementedError).
    Graduation is best-effort per CONTEXT D-07.
    """
    # INTEL's M2716 row: the bare name also names the SGS-THOMSON and ST rows.
    result = resolve_chip("M2716@INTEL", db=db)
    assert isinstance(result, dict)
    assert result.get("memory-size", 0) > 0
    # 25V chips dispatch to configure_eprom via protocol 0x0B (EPROM_LEGACY).
    assert result.get("vpp_mv") == 25000
    assert result.get("algorithm") == 11


def test_resolve_chip_adapter_required_raises_not_implemented():
    """An adapter-required row must raise ChipNotImplementedError.

    Proves the guard is driven by support_status, not the incidental etype
    string: the synthetic row is a copy of a supported EEPROM row, and only its
    support_status differs. The shipped database has no adapter-required row.
    """
    with pytest.raises(ChipNotImplementedError):
        resolve_chip(ADAPTER_REQUIRED_TEST_CHIP, db=adapter_required_db())


def test_the_promoted_dip24_2816_rows_resolve(db):
    """AT28C04 and AT28C16 were adapter-required. They now resolve on 0x0D."""
    for chip in ("AT28C04", "AT28C16", "28C16A", "UPD28C04"):
        wire = resolve_chip(chip, db=db)
        assert wire["algorithm"] == 0x0D
        assert wire["page-size"] == 1


def test_resolve_chip_supported_still_resolves(db):
    """W27C512 (supported UV-EPROM) must still resolve to a programmer dict (no regression)."""
    result = resolve_chip("W27C512", db=db)
    assert isinstance(result, dict)
    assert result.get("memory-size", 0) > 0


def test_resolve_chip_not_found_still_raises_chip_not_found(db):
    """A genuinely missing chip name still raises ChipNotFoundError (not ChipNotImplementedError).

    not-found must take precedence over the support_status guard: an absent chip
    cannot have a support_status, so the guard must never mask a genuine miss.
    """
    with pytest.raises(ChipNotFoundError):
        resolve_chip("NOTACHIP_XYZ_DOESNOTEXIST", db=db)


def test_resolve_chip_guard_fires_before_convert_to_programmer(db):
    """No serial bytes (wire dict) are produced when resolve_chip raises for a non-supported chip.

    Patches db.convert_to_programmer to detect if it is called.  If the support_status
    guard fires correctly (BEFORE convert_to_programmer), the mock must never be called
    when ChipNotImplementedError is raised.
    """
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
    """A supported-but-algorithm-less entry raises ChipNotImplementedError with
    convert_to_programmer never called (no wire dict, no serial byte).

    Constructs a deliberately-broken synthetic raw record (support_status=
    "supported" yet programming.algorithm missing/0) via patch.object on
    get_eprom_config, so the NEW algorithm guard fires -- not the pre-existing
    support_status guard.
    """
    broken_raw_config = {
        "support_status": "supported",
        "programming": broken_programming,
    }
    with patch.object(
        db, "get_eprom_config", return_value=(broken_raw_config, "TESTMFG")
    ):
        with patch.object(db, "convert_to_programmer") as mock_convert:
            with pytest.raises(ChipNotImplementedError):
                resolve_chip("BROKEN_OVERRIDE_CHIP", db=db)
            mock_convert.assert_not_called()


def test_the_27011_rows_are_not_supported(db):
    """The 27011 is page-addressed: 128 KB through 14 address lines. Reading it
    would repeat the first 16 KB eight times (henols/firestarter#136). The
    generator gives the rows a status that says so, and resolve_chip refuses
    them on it. The refusal names the status only."""
    for name in ("AT27C011", "D27011", "D27C011"):
        raw, _ = db.get_eprom_config(name)
        assert raw["support_status"] == "protocol-not-implemented"
        with pytest.raises(
            ChipNotImplementedError, match=f"^{name}: protocol-not-implemented$"
        ):
            resolve_chip(name, db)


def test_resolve_chip_refuses_a_pin_map_narrower_than_the_chip(db):
    """A local override can mark a narrow row supported. The bus-width guard
    still refuses it."""
    raw, _ = db.get_eprom_config("D27011")
    raw["support_status"] = "supported"
    del raw["unsupported_reason"]
    with pytest.raises(
        ChipNotImplementedError, match="its pin map has 14 address lines"
    ):
        resolve_chip("D27011", db)


@pytest.mark.parametrize("name", ["2532", "MBM27C1000"])
def test_resolve_chip_refuses_an_address_line_on_a_ce_or_oe_pin(db, name):
    """2532 has A11 on pin 18 and the 27C301 layout has A16 on pin 24: the
    shield drives those pins as CE and OE. The rows are adapter-required; an
    override that marks one supported is still refused before any wire."""
    raw, _ = db.get_eprom_config(name)
    assert raw["support_status"] == "adapter-required"
    raw["support_status"] = "supported"
    del raw["unsupported_reason"]
    with pytest.raises(ChipNotImplementedError, match="drives as CE or OE"):
        resolve_chip(name, db)


@pytest.mark.parametrize(
    ("name", "status", "match"),
    [
        ("SST28SF040", "read-only", "12V on socket pin 1"),
        ("SST28LF040", "protocol-not-implemented", "operating VCC is 3.3V"),
        ("SST28VF040", "protocol-not-implemented", "operating VCC is 3.3V"),
    ],
)
def test_the_sst28_rows_are_not_supported(db, name, status, match):
    """Algorithm 0x10 puts 12V on socket pin 1, which is A18 on these parts
    (henols/firestarter#154). The 5V row is read-only; the 3V rows are refused.
    resolve_chip refuses each of them unless the caller opens a read. The `match`
    text is in the row's reason, which the refusal does not show."""
    raw, _ = db.get_eprom_config(name)
    assert raw["support_status"] == status
    assert match in raw["unsupported_reason"]
    with pytest.raises(ChipNotImplementedError) as exc:
        resolve_chip(name, db)
    assert str(exc.value) == f"{name}: {status}"


def test_a_supported_override_of_a_read_only_row_is_still_refused_on_pin_1(db):
    """read_only_ok never lifts the 0x10 pin-1 guard for a row marked supported."""
    raw, _ = db.get_eprom_config("SST28SF040")
    raw["support_status"] = "supported"
    with pytest.raises(ChipNotImplementedError, match="uses pin 1 as an address"):
        resolve_chip("SST28SF040", db, read_only_ok=True)


def test_resolve_chip_refuses_an_intel_28f_chip_with_a_bus_line_on_pin_1(db):
    """A local override can mark an SST28SF040 row supported. The 0x10 guard
    still refuses it before any wire."""
    raw, _ = db.get_eprom_config("SST28SF040")
    raw["support_status"] = "supported"
    del raw["unsupported_reason"]
    with pytest.raises(ChipNotImplementedError, match="uses pin 1 as an address"):
        resolve_chip("SST28SF040", db)


def test_resolve_chip_refuses_pin_1_inside_an_18_line_bus(db):
    """The guard checks which pins the bus uses, not how many lines it has:
    an override map that puts A17 on pin 1 is refused for an 18-line chip."""
    pins = copy.deepcopy(db.pin_maps["DIP32_STD"]["pins"])
    pins["address-bus-pins"][17] = 1
    del pins["vpp-pin"]
    db.pin_maps["TEST_A17_ON_PIN_1"] = {"pins": pins}
    raw, _ = db.get_eprom_config("P28F020")
    raw["pinout"] = "TEST_A17_ON_PIN_1"
    with pytest.raises(ChipNotImplementedError, match="uses pin 1 as an address"):
        resolve_chip("P28F020", db)


def test_the_0x10_guard_refuses_exactly_the_rows_the_generator_refuses(db):
    """The generator and resolve_chip each encode the 0x10 pin-1 rule. With
    every 0x10 row forced to supported, resolve_chip refuses a row on the
    pin-1 rule exactly when the generator gave that row the pin-1 reason."""
    rows = [
        (mfg, chip)
        for mfg, chips in db.proms.items()
        for chip in chips
        if chip["programming"]["algorithm"] == 0x10
    ]
    assert rows
    for mfg, chip in rows:
        # The generator gives the 5V row the pin-1 reason and the 3V row the VCC
        # reason; both sit on the pin map that puts A18 on pin 1.
        flagged = chip["pinout"] == "DIP32_SST39SF040"
        chip["support_status"] = "supported"
        chip.pop("unsupported_reason", None)
        # SST28LF040 is a 3V part; hold VCC at 5V so only the pin-1 rule acts.
        chip["electrical"]["vcc_mv"] = 5000
        name = f"{chip['part_number'].split(',')[0]}@{mfg}"
        try:
            resolve_chip(name, db)
            refused = False
        except ChipNotImplementedError as exc:
            assert "socket pin 1" in str(exc), name
            refused = True
        assert refused == flagged, name


@pytest.mark.parametrize(
    ("name", "vcc"),
    [("SST39VF040", "3V"), ("AT28LV64", "3.3V"), ("DS1230W(RW3.3V)", "3.3V")],
)
def test_a_3v_part_is_refused(db, name, vcc):
    """The shield supplies 5V. A part whose VPP byte names a lower VCC is
    refused. The voltage is in the row's reason; the refusal names the status only."""
    raw, _ = db.get_eprom_config(name)
    assert raw["support_status"] == "protocol-not-implemented"
    assert f"VCC is {vcc}, but the shield" in raw["unsupported_reason"]
    with pytest.raises(ChipNotImplementedError) as exc:
        resolve_chip(name, db)
    assert str(exc.value) == f"{name}: protocol-not-implemented"


def test_a_5v_class_vpp_byte_vcc_keeps_the_row_supported(db):
    """AT29C040's VPP byte names 4.75V, a 5V-class value: the row stays as it was."""
    raw, _ = db.get_eprom_config("AT29C040")
    assert raw["electrical"]["vcc_mv"] == 5000
    assert resolve_chip("AT29C040", db)["algorithm"] == 0x05


def test_a_wide_voltage_part_with_a_datasheet_override_is_supported(db):
    """FM16W08's VPP byte names 3.3V but the datasheet range is 2.7-5.5V, so a
    cited override sets vcc_mv to the 5V rail and the row resolves
    (henols/firestarter#171)."""
    raw, _ = db.get_eprom_config("FM16W08")
    assert raw["support_status"] == "supported"
    assert raw["electrical"]["vcc_mv"] == 5000
    resolve_chip("FM16W08", db)


def test_resolve_chip_refuses_a_3v_part_that_an_override_marks_supported(db):
    raw, _ = db.get_eprom_config("SST39VF040")
    raw["support_status"] = "supported"
    del raw["unsupported_reason"]
    with pytest.raises(ChipNotImplementedError, match="shield supplies 5V"):
        resolve_chip("SST39VF040", db)


def test_the_vcc_guard_refuses_exactly_the_rows_the_generator_refuses(db):
    """The generator and resolve_chip each encode the 4.5V VCC rule. With every
    row forced to supported, resolve_chip refuses a row on the VCC rule exactly
    when the generator gave that row the VCC reason, or when the row already
    had another reason and a VCC below 4.5V (SST28LF040)."""
    checked = 0
    for mfg, chips in db.proms.items():
        for chip in chips:
            low_vcc = chip["electrical"]["vcc_mv"] < 4500
            if "shield supplies 5V" in chip.get("unsupported_reason", ""):
                assert low_vcc, chip["part_number"]
            chip["support_status"] = "supported"
            chip.pop("unsupported_reason", None)
            name = db.qualified_chip_name(chip["part_number"].split(",")[0], chip, mfg)
            try:
                resolve_chip(name, db)
                refused = False
            except ChipNotImplementedError as exc:
                refused = "shield supplies 5V" in str(exc)
            assert refused == low_vcc, name
            checked += 1
    assert checked == 748


def test_resolve_chip_accepts_an_18_line_intel_28f_chip(db):
    data = resolve_chip("P28F020", db)
    assert data["algorithm"] == 0x10
    assert len(data["bus-config"]["bus"]) == 18


def test_every_supported_intel_28f_chip_drives_we_on_pin_31(db):
    """The 0x10 handler writes commands with WE low and polls the status
    register with WE high. Without an rw line, pin 31 stays low for every
    read, so each supported 0x10 row must send pin 31 as its rw line and
    pin 1 as its VPP line."""
    rows = [
        (mfg, chip)
        for mfg, chips in db.proms.items()
        for chip in chips
        if chip["programming"]["algorithm"] == 0x10
        and chip.get("support_status", "supported") == "supported"
    ]
    assert len(rows) == 37
    for mfg, chip in rows:
        name = f"{chip['part_number'].split(',')[0]}@{mfg}"
        bus_config = resolve_chip(name, db)["bus-config"]
        assert bus_config["rw-pin"] == pin_conversions[32][31], name
        assert bus_config["vpp-pin"] == pin_conversions[32][1], name
        assert bus_config["rw-pin"] not in bus_config["bus"], name


def test_resolve_chip_accepts_a_bus_that_covers_the_chip(db):
    assert len(resolve_chip("AM27C010", db)["bus-config"]["bus"]) == 17


def test_read_only_row_is_refused_by_default():
    """A read-only row (SST28SF040) is refused unless the caller opts in."""
    db = EpromDatabase(skip_local_override=True)
    with pytest.raises(ChipNotImplementedError):
        resolve_chip("SST28SF040", db=db)


def test_read_only_row_resolves_with_read_only_ok():
    db = EpromDatabase(skip_local_override=True)
    assert resolve_chip("SST28SF040", db=db, read_only_ok=True)


def test_read_only_ok_does_not_unlock_other_refused_rows():
    """read_only_ok only admits the read-only status, not 3V or adapter rows."""
    db = EpromDatabase(skip_local_override=True)
    with pytest.raises(ChipNotImplementedError):
        resolve_chip("AM27LV010", db=db, read_only_ok=True)


def test_list_marks_the_read_only_row(db, caplog):
    import logging

    from firestarter.eprom_info import print_eprom_list_table

    rows = [r for r in db.get_eproms() if r["name"].startswith("SST28SF040")]
    assert rows and all(r["support_status"] == "read-only" for r in rows)
    spec = type("S", (), {"db": db, "resolve_type_label": lambda *a: "Flash"})()
    with caplog.at_level(logging.INFO):
        print_eprom_list_table(rows, spec)
    assert "[RO]" in caplog.text
