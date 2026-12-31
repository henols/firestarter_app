"""Tests for the chip override file and its loader and apply functions in
tools/build_db.py.

A correct override file never reaches the refusals, so a green
`python tools/build_db.py` run does not test them. `tools/` is outside ruff,
mypy and coverage: this module is their only coverage.
"""

import json
from pathlib import Path

import pytest

from tools import build_db

_APP_ROOT = Path(__file__).resolve().parent.parent
_OVERRIDES_FILE = _APP_ROOT / "tools" / "chip_overrides.json"

_PART = ["MBM27C1000P", "MBM27C1000"]
_KEY = ("FUJITSU", "MBM27C1000P,MBM27C1000")

_DECODED_TEMPLATE = {
    "electrical.type": "UV-EPROM",
    "electrical.size_bytes": 131072,
    "electrical.pin_count": 32,
    "electrical.vpp_mv": 12500,
    "electrical.vcc_mv": 5000,
    "electrical.vdd_mv": 6500,
    "programming.pulse_duration_us": 100,
    "programming.page_size": 0,
    "programming.chip_id_value": "0x00000000",
}


def _decoded(**changes):
    decoded = dict(_DECODED_TEMPLATE)
    decoded.update(changes)
    return decoded


def _row(part_number="MBM27C1000P,MBM27C1000", **sections):
    return {"part_number": part_number, **sections}


def _apply(row, decoded, part=_PART, mfg="FUJITSU"):
    overrides = {(mfg, row["part_number"]): row}
    used, redundant = set(), []
    build_db.apply_override(overrides, mfg, part, decoded, used, redundant)
    return used, redundant


def _write(tmp_path, data):
    path = tmp_path / "chip_overrides.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


# Loader


def test_well_formed_file_loads(tmp_path):
    path = _write(
        tmp_path,
        {
            "ALPHA": [
                _row("ONE", electrical={"vpp_mv": 12500}),
                _row("TWO,TWO-A", programming={"pulse_duration_us": 500}),
            ],
            "ZEBRA": [_row("THREE", electrical={"type": "EEPROM"})],
        },
    )
    rows = build_db.load_chip_overrides(path)
    assert set(rows) == {
        ("ALPHA", "ONE"),
        ("ALPHA", "TWO,TWO-A"),
        ("ZEBRA", "THREE"),
    }, rows


@pytest.mark.parametrize(
    "data, match",
    [
        ([], "top level"),
        ({"ZEBRA": [_row("A", electrical={"vpp_mv": 1})], "ALPHA": []}, "ascending"),
        ({"ALPHA": []}, "non-empty list"),
        (
            {
                "ALPHA": [
                    _row("B", electrical={"vpp_mv": 1}),
                    _row("A", electrical={"vpp_mv": 1}),
                ]
            },
            "ascending",
        ),
        (
            {
                "ALPHA": [
                    _row("A", electrical={"vpp_mv": 1}),
                    _row("A", electrical={"vpp_mv": 2}),
                ]
            },
            "unique",
        ),
        ({"ALPHA": [_row("A,,B", electrical={"vpp_mv": 1})]}, "unique names"),
        ({"ALPHA": [_row("A,A", electrical={"vpp_mv": 1})]}, "unique names"),
        ({"ALPHA": [{"electrical": {"vpp_mv": 1}}]}, "part_number"),
        (
            {"ALPHA": [_row("A", datasheet="x.pdf", electrical={"vpp_mv": 1})]},
            "unknown keys",
        ),
        (
            {"ALPHA": [_row("A", electrical={"vpp_mv": 1, "pinout": "X"})]},
            "unknown fields",
        ),
        ({"ALPHA": [_row("A", programming={"algorithm": 7})]}, "unknown fields"),
        ({"ALPHA": [_row("A")]}, "sets no field"),
        ({"ALPHA": [_row("A", electrical={})]}, "non-empty object"),
    ],
)
def test_malformed_file_raises(tmp_path, data, match):
    with pytest.raises(ValueError, match=match):
        build_db.load_chip_overrides(_write(tmp_path, data))


def test_shipped_file_loads():
    assert build_db.load_chip_overrides(str(_OVERRIDES_FILE))


# Apply


def test_named_field_is_replaced_and_the_rest_kept():
    decoded = _decoded()
    used, redundant = _apply(_row(programming={"pulse_duration_us": 500}), decoded)
    assert decoded == _decoded(**{"programming.pulse_duration_us": 500}), decoded
    assert used == {_KEY} and redundant == []


def test_page_size_is_overridable_from_the_not_delivered_sentinel():
    decoded = _decoded()
    _apply(_row(programming={"page_size": 32}), decoded)
    assert decoded["programming.page_size"] == 32, decoded


def test_type_is_overridable_inside_the_eprom_family():
    decoded = _decoded(**{"electrical.type": "EEPROM"})
    _apply(_row(electrical={"type": "UV-EPROM"}), decoded)
    assert decoded["electrical.type"] == "UV-EPROM", decoded


@pytest.mark.parametrize(
    "live, value", [("SRAM", "EEPROM"), ("UV-EPROM", "Flash/EEPROM")]
)
def test_type_override_outside_the_eprom_family_raises(live, value):
    with pytest.raises(ValueError, match="another build path"):
        _apply(_row(electrical={"type": value}), _decoded(**{"electrical.type": live}))


def test_chip_id_value_is_overridable():
    decoded = _decoded()
    _apply(_row(programming={"chip_id_value": "0x000098d3"}), decoded)
    assert decoded["programming.chip_id_value"] == "0x000098d3", decoded


@pytest.mark.parametrize(
    "section, value",
    [
        ({"electrical": {"vpp_mv": 12500.0}}, "float"),
        ({"electrical": {"vpp_mv": True}}, "bool"),
        ({"programming": {"chip_id_value": 0x98D3}}, "int"),
    ],
)
def test_value_of_another_type_raises_without_coercion(section, value):
    with pytest.raises(ValueError, match="coerce") as exc:
        _apply(_row(**section), _decoded())
    assert value in str(exc.value), exc.value


def test_value_the_decode_already_gives_is_reported_redundant():
    decoded = _decoded()
    row = _row(electrical={"vpp_mv": 12500, "vdd_mv": 6000})
    used, redundant = _apply(row, decoded)
    assert redundant == [(_KEY, "electrical.vpp_mv", 12500)], redundant
    assert decoded["electrical.vdd_mv"] == 6000, decoded
    assert used == {_KEY}


def test_redundant_values_are_printed_for_removal(capsys):
    build_db.report_redundant_overrides([(_KEY, "electrical.vpp_mv", 12500)] * 2)
    lines = capsys.readouterr().err.splitlines()
    assert lines == [
        "REDUNDANT: FUJITSU/MBM27C1000P,MBM27C1000: electrical.vpp_mv 12500 is "
        "the decoded value. Remove it from chip_overrides.json."
    ], lines


def test_unknown_field_path_raises():
    decoded = _decoded()
    del decoded["programming.page_size"]
    with pytest.raises(ValueError, match="overridable"):
        _apply(_row(programming={"page_size": 32}), decoded)


def test_row_of_other_names_changes_nothing():
    decoded = _decoded()
    used, _ = _apply(_row("MBM27C1000P", electrical={"vpp_mv": 13000}), decoded)
    assert decoded == _decoded() and used == set()


def test_case_differing_manufacturer_matches_no_row():
    decoded = _decoded()
    overrides = {("Fujitsu", _KEY[1]): _row(electrical={"vpp_mv": 13000})}
    used = set()
    build_db.apply_override(overrides, "FUJITSU", _PART, decoded, used, [])
    assert used == set() and decoded == _decoded()


def test_unused_row_raises_naming_it():
    rows = {("INTEL", "2732A"): _row("2732A", electrical={"vpp_mv": 21000})}
    with pytest.raises(ValueError, match="INTEL/2732A"):
        build_db.check_all_rows_used(rows, set(), str(_OVERRIDES_FILE))
    build_db.check_all_rows_used(rows, set(rows), str(_OVERRIDES_FILE))


# Rows of their own

_ROW_NAMES = ["2732", "2732A", "M2732", "M2732A"]


def _overrides(*part_numbers):
    return {
        ("INTEL", pn): _row(pn, electrical={"vpp_mv": 21000}) for pn in part_numbers
    }


def test_without_override_the_row_is_one_partition():
    assert build_db.alias_partitions({}, "INTEL", _ROW_NAMES) == [_ROW_NAMES]


def test_override_of_the_whole_row_is_one_partition():
    overrides = _overrides(",".join(_ROW_NAMES))
    assert build_db.alias_partitions(overrides, "INTEL", _ROW_NAMES) == [_ROW_NAMES]


def test_override_of_some_names_is_a_row_of_its_own_after_the_rest():
    overrides = _overrides("2732A,M2732A")
    parts = build_db.alias_partitions(overrides, "INTEL", _ROW_NAMES)
    assert parts == [["2732", "M2732"], ["2732A", "M2732A"]], parts


def test_two_splits_follow_the_rest_in_upstream_order():
    overrides = _overrides("M2732A", "2732A")
    parts = build_db.alias_partitions(overrides, "INTEL", _ROW_NAMES)
    assert parts == [["2732", "M2732"], ["2732A"], ["M2732A"]], parts


def test_splits_that_take_every_name_leave_no_rest():
    overrides = _overrides("2732,2732A", "M2732,M2732A")
    parts = build_db.alias_partitions(overrides, "INTEL", _ROW_NAMES)
    assert parts == [["2732", "2732A"], ["M2732", "M2732A"]], parts


def test_split_of_another_manufacturer_is_ignored():
    overrides = {("AMD", "2732A"): _row("2732A", electrical={"vpp_mv": 21000})}
    assert build_db.alias_partitions(overrides, "INTEL", _ROW_NAMES) == [_ROW_NAMES]


def test_overlapping_splits_raise():
    with pytest.raises(ValueError, match="share a name"):
        build_db.alias_partitions(
            _overrides("2732A,M2732A", "M2732A"), "INTEL", _ROW_NAMES
        )


def test_split_names_out_of_upstream_order_raise():
    with pytest.raises(ValueError, match="order"):
        build_db.alias_partitions(_overrides("M2732A,2732A"), "INTEL", _ROW_NAMES)


def test_row_that_names_one_row_and_splits_another_raises():
    key = ("INTEL", "2732A")
    with pytest.raises(ValueError, match="INTEL/2732A"):
        build_db.check_split_or_matched({key}, {key})
    build_db.check_split_or_matched({key}, set())


# The shipped database

_DB = json.loads(
    (_APP_ROOT / "firestarter" / "data" / "chip_database.json").read_text(
        encoding="utf-8"
    )
)
_SHIPPED = build_db.load_chip_overrides(str(_OVERRIDES_FILE))


@pytest.mark.parametrize("key", sorted(_SHIPPED), ids=build_db._row_label)
def test_shipped_database_carries_every_override_value(key):
    mfg_name, part_number = key
    rows = [r for r in _DB[mfg_name] if r["part_number"] == part_number]
    assert rows, key
    for row in rows:
        for section in build_db._ROW_SECTIONS:
            for field, value in _SHIPPED[key].get(section, {}).items():
                assert row[section][field] == value, (key, section, field, row)


def test_split_names_leave_the_row_and_the_rest_keep_the_decode():
    """NM27C020 is a row of its own. The names left on the upstream row keep
    the decoded pulse width."""
    split = _SHIPPED[("FAIRCHILD", "NM27C020")]["programming"]["pulse_duration_us"]
    rest = [
        r
        for r in _DB["FAIRCHILD"]
        if {"NM27LV020", "NM27P020"} & set(r["part_number"].split(","))
    ]
    assert len(rest) == 1, rest
    assert "NM27C020" not in rest[0]["part_number"].split(","), rest
    assert rest[0]["programming"]["pulse_duration_us"] != split, rest
