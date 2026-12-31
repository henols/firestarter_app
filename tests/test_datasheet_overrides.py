"""Tests for `load_datasheet_overrides` and `apply_datasheet_override` of
tools/build_db.py, and for the shape of the shipped override file.

A correct override file never reaches the refusals, so a green
`python tools/build_db.py` run does not test them. `tools/` is outside ruff,
mypy and coverage: this module is their only coverage.
"""

import json
import os
from pathlib import Path

import pytest

from tools import build_db

_HERE = Path(__file__).resolve().parent
_APP_ROOT = _HERE.parent

_ROW_KEY = "FUJITSU/MBM27C1000"
_ALIAS_SET = {"MBM27C1000P", "MBM27C1000"}

_DECODED_TEMPLATE = {
    "electrical.size_bytes": 131072,
    "electrical.pin_count": 32,
    "electrical.vpp_mv": 12500,
    "electrical.vcc_mv": 5000,
    "electrical.vdd_mv": 6500,
    "programming.pulse_duration_us": 100,
}


def _decoded():
    return dict(_DECODED_TEMPLATE)


def test_happy_path_substitutes_named_field_only():
    overrides = {
        _ROW_KEY: {"fields": {"programming.pulse_duration_us": {"was": 100, "is": 500}}}
    }
    decoded = _decoded()
    build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)
    assert decoded["programming.pulse_duration_us"] == 500, decoded
    untouched = {
        k: v for k, v in decoded.items() if k != "programming.pulse_duration_us"
    }
    expected_untouched = {
        k: v
        for k, v in _DECODED_TEMPLATE.items()
        if k != "programming.pulse_duration_us"
    }
    assert untouched == expected_untouched, untouched


def test_page_size_is_overridable_from_the_not_delivered_sentinel():
    overrides = {_ROW_KEY: {"fields": {"programming.page_size": {"was": 0, "is": 32}}}}
    decoded = {**_decoded(), "programming.page_size": 0}
    build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)
    assert decoded["programming.page_size"] == 32, decoded


def test_type_is_overridable_from_eeprom_to_uv_eprom():
    overrides = {
        _ROW_KEY: {"fields": {"electrical.type": {"was": "EEPROM", "is": "UV-EPROM"}}}
    }
    decoded = {**_decoded(), "electrical.type": "EEPROM"}
    build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)
    assert decoded["electrical.type"] == "UV-EPROM", decoded


@pytest.mark.parametrize(
    ("was", "is_"),
    [
        ("EEPROM", "SRAM"),
        ("UV-EPROM", "Flash/EEPROM"),
        ("SRAM", "UV-EPROM"),
        ("Flash/EEPROM", "EEPROM"),
    ],
)
def test_type_override_outside_the_eprom_family_raises(was, is_):
    overrides = {_ROW_KEY: {"fields": {"electrical.type": {"was": was, "is": is_}}}}
    decoded = {**_decoded(), "electrical.type": was}
    with pytest.raises(ValueError) as exc:
        build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)
    message = str(exc.value)
    assert _ROW_KEY in message, message
    assert "electrical.type" in message, message
    assert decoded["electrical.type"] == was, decoded


def test_stale_type_override_raises():
    overrides = {
        _ROW_KEY: {"fields": {"electrical.type": {"was": "EEPROM", "is": "UV-EPROM"}}}
    }
    decoded = {**_decoded(), "electrical.type": "UV-EPROM"}
    with pytest.raises(ValueError, match="stale"):
        build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)


def test_chip_id_value_is_an_overridable_field():
    assert "programming.chip_id_value" in build_db._OVERRIDABLE_DECODED_FIELDS


def test_chip_id_value_is_overridable():
    overrides = {
        _ROW_KEY: {
            "fields": {
                "programming.chip_id_value": {"was": "0x00001fdc", "is": "0x00001fbc"}
            }
        }
    }
    decoded = {**_decoded(), "programming.chip_id_value": "0x00001fdc"}
    build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)
    assert decoded == {**_DECODED_TEMPLATE, "programming.chip_id_value": "0x00001fbc"}


def test_chip_id_value_stale_was_raises():
    overrides = {
        _ROW_KEY: {
            "fields": {
                "programming.chip_id_value": {"was": "0x00001fdd", "is": "0x00001fbc"}
            }
        }
    }
    decoded = {**_decoded(), "programming.chip_id_value": "0x00001fdc"}
    with pytest.raises(ValueError) as exc:
        build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)
    message = str(exc.value)
    assert "0x00001fdd" in message, message
    assert "0x00001fdc" in message, message


def test_chip_id_value_integer_was_does_not_match_the_string_decode():
    overrides = {
        _ROW_KEY: {
            "fields": {"programming.chip_id_value": {"was": 0x1FDC, "is": 0x1FBC}}
        }
    }
    decoded = {**_decoded(), "programming.chip_id_value": "0x00001fdc"}
    with pytest.raises(ValueError):
        build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)


def test_stale_recorded_prior_raises():
    overrides = {
        _ROW_KEY: {"fields": {"programming.pulse_duration_us": {"was": 999, "is": 500}}}
    }
    decoded = _decoded()
    with pytest.raises(ValueError) as exc:
        build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)
    message = str(exc.value)
    assert _ROW_KEY in message, message
    assert "programming.pulse_duration_us" in message, message
    assert "999" in message, message
    assert "100" in message, message


def test_unknown_field_path_raises():
    overrides = {_ROW_KEY: {"fields": {"programming.algorithm": {"was": 7, "is": 8}}}}
    decoded = _decoded()
    with pytest.raises(ValueError) as exc:
        build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)
    message = str(exc.value)
    assert _ROW_KEY in message, message
    assert "programming.algorithm" in message, message


def test_noop_override_raises():
    overrides = {
        _ROW_KEY: {"fields": {"programming.pulse_duration_us": {"was": 100, "is": 100}}}
    }
    decoded = _decoded()
    with pytest.raises(ValueError) as exc:
        build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)
    message = str(exc.value)
    assert _ROW_KEY in message, message
    assert "programming.pulse_duration_us" in message, message
    assert "100" in message, message


def test_empty_overrides_is_a_control_noop():
    decoded = _decoded()
    result = build_db.apply_datasheet_override({}, "FUJITSU", _ALIAS_SET, decoded)
    assert result == _DECODED_TEMPLATE, result


def test_absent_file_returns_empty_mapping():
    missing = _APP_ROOT / "tools" / "does-not-exist-197.json"
    assert not missing.exists(), missing
    result = build_db.load_datasheet_overrides(str(missing))
    assert result == {}, result


def test_case_differing_key_matches_no_row():
    overrides = {
        _ROW_KEY: {"fields": {"programming.pulse_duration_us": {"was": 100, "is": 500}}}
    }
    decoded = _decoded()
    build_db.apply_datasheet_override(overrides, "fujitsu", {"mbm27c1000"}, decoded)
    assert decoded == _DECODED_TEMPLATE, decoded


def test_unmatched_override_key_raises_after_the_loop_not_inside_it():
    overrides = {
        _ROW_KEY: {
            "datasheet": "UNSOURCED",
            "note": "test fixture, no row will ever match this alias set",
            "fields": {"programming.pulse_duration_us": {"was": 100, "is": 500}},
        }
    }
    decoded = _decoded()
    consumed = set()
    result = build_db.apply_datasheet_override(
        overrides, "NOBODY", {"NOTHING"}, decoded, consumed_keys=consumed
    )
    assert result == _DECODED_TEMPLATE, result
    assert consumed == set(), consumed
    with pytest.raises(ValueError) as exc:
        build_db.check_all_override_keys_consumed(overrides, consumed)
    message = str(exc.value)
    assert _ROW_KEY in message, message


def test_duplicate_target_raises_naming_both_keys():
    overrides = {
        "INTEL/M2732": {
            "datasheet": "UNSOURCED",
            "note": "test fixture",
            "fields": {"electrical.vpp_mv": {"was": 18000, "is": 25000}},
        },
        "INTEL/M2732A": {
            "datasheet": "UNSOURCED",
            "note": "test fixture",
            "fields": {"electrical.vpp_mv": {"was": 18000, "is": 21000}},
        },
    }
    decoded = _decoded()
    decoded["electrical.vpp_mv"] = 18000
    with pytest.raises(ValueError) as exc:
        build_db.apply_datasheet_override(
            overrides, "INTEL", {"M2732", "M2732A"}, decoded
        )
    message = str(exc.value)
    assert "'INTEL/M2732'" in message, message
    assert "'INTEL/M2732A'" in message, message


def test_unsorted_file_raises_naming_first_out_of_order_key(tmp_path):
    override_file = tmp_path / "overrides.json"
    entry = {
        "datasheet": "UNSOURCED",
        "note": "test fixture",
        "fields": {"electrical.vpp_mv": {"was": 18000, "is": 25000}},
    }
    override_file.write_text(
        json.dumps({"ZEBRA/ALPHA": entry, "ALPHA/ZEBRA": entry}), encoding="utf-8"
    )
    with pytest.raises(ValueError) as exc:
        build_db.load_datasheet_overrides(str(override_file))
    message = str(exc.value)
    assert "ZEBRA/ALPHA" in message, message
    assert "ALPHA/ZEBRA" in message, message


def test_type_mismatch_float_vs_int_raises_without_coercion():
    overrides = {
        _ROW_KEY: {
            "fields": {"programming.pulse_duration_us": {"was": 100.0, "is": 500}}
        }
    }
    decoded = _decoded()
    with pytest.raises(ValueError) as exc:
        build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)
    message = str(exc.value)
    assert _ROW_KEY in message, message
    assert "programming.pulse_duration_us" in message, message
    assert "100.0" in message, message


def test_boolean_does_not_satisfy_integer_type_check():
    overrides = {_ROW_KEY: {"fields": {"electrical.pin_count": {"was": True, "is": 2}}}}
    decoded = _decoded()
    decoded["electrical.pin_count"] = 1
    with pytest.raises(ValueError) as exc:
        build_db.apply_datasheet_override(overrides, "FUJITSU", _ALIAS_SET, decoded)
    message = str(exc.value)
    assert _ROW_KEY in message, message
    assert "electrical.pin_count" in message, message


def test_missing_datasheet_key_raises(tmp_path):
    override_file = tmp_path / "overrides.json"
    override_file.write_text(
        json.dumps(
            {
                _ROW_KEY: {
                    "fields": {"programming.pulse_duration_us": {"was": 100, "is": 500}}
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as exc:
        build_db.load_datasheet_overrides(str(override_file))
    message = str(exc.value)
    assert _ROW_KEY in message, message
    assert "datasheet" in message, message


def test_missing_or_empty_fields_raises(tmp_path):
    override_file = tmp_path / "overrides.json"
    override_file.write_text(
        json.dumps({_ROW_KEY: {"datasheet": "UNSOURCED", "note": "x", "fields": {}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as exc:
        build_db.load_datasheet_overrides(str(override_file))
    message = str(exc.value)
    assert _ROW_KEY in message, message
    assert "fields" in message, message


def test_well_formed_multi_entry_file_loads_without_raising(tmp_path):
    override_file = tmp_path / "overrides.json"
    override_file.write_text(
        json.dumps(
            {
                "ALPHA/ONE": {
                    "datasheet": "UNSOURCED",
                    "note": "x",
                    "fields": {"electrical.vpp_mv": {"was": 18000, "is": 25000}},
                },
                "ZEBRA/TWO": {
                    "datasheet": "UNSOURCED",
                    "note": "y",
                    "fields": {
                        "programming.pulse_duration_us": {"was": 100, "is": 500}
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    result = build_db.load_datasheet_overrides(str(override_file))
    assert set(result) == {"ALPHA/ONE", "ZEBRA/TWO"}, result


_SPLIT_ROW = ["2732", "2732A", "M2732", "M2732A"]


def _split_entry(split, was=25000, is_=21000):
    return {
        "datasheet": "UNSOURCED",
        "note": "test fixture",
        "split": split,
        "fields": {"electrical.vpp_mv": {"was": was, "is": is_}},
    }


def test_row_without_split_is_one_partition_in_upstream_order():
    overrides = {
        "INTEL/2732A": {
            "datasheet": "UNSOURCED",
            "note": "test fixture",
            "fields": {"electrical.vpp_mv": {"was": 25000, "is": 21000}},
        }
    }
    parts = build_db.alias_partitions(overrides, "INTEL", _SPLIT_ROW)
    assert parts == [_SPLIT_ROW], parts


def test_split_emits_two_rows_and_only_the_split_row_gets_the_fields():
    overrides = {"INTEL/2732A": _split_entry(["2732A", "M2732A"])}
    parts = build_db.alias_partitions(overrides, "INTEL", _SPLIT_ROW)
    assert parts == [["2732", "M2732"], ["2732A", "M2732A"]], parts

    consumed = set()
    emitted = []
    for part in parts:
        decoded = {**_decoded(), "electrical.vpp_mv": 25000}
        build_db.apply_datasheet_override(
            overrides, "INTEL", set(part), decoded, consumed_keys=consumed
        )
        emitted.append((",".join(part), decoded["electrical.vpp_mv"]))
    assert emitted == [("2732,M2732", 25000), ("2732A,M2732A", 21000)], emitted
    build_db.check_all_override_keys_consumed(overrides, consumed)


def test_two_splits_leave_the_remainder_first():
    row = ["MBM2732", "MBM2732A", "MBM27C32", "MBM27C32A"]
    overrides = {
        "FUJITSU/MBM2732": _split_entry(["MBM2732"], 18000, 25000),
        "FUJITSU/MBM2732A": _split_entry(["MBM2732A"], 18000, 21000),
    }
    parts = build_db.alias_partitions(overrides, "FUJITSU", row)
    assert parts == [["MBM27C32", "MBM27C32A"], ["MBM2732"], ["MBM2732A"]], parts


def test_split_alias_missing_from_row_raises():
    overrides = {"INTEL/2732A": _split_entry(["2732A", "M2732B"])}
    with pytest.raises(ValueError) as exc:
        build_db.alias_partitions(overrides, "INTEL", _SPLIT_ROW)
    message = str(exc.value)
    assert "INTEL/2732A" in message, message
    assert "M2732B" in message, message


def test_overlapping_splits_raise():
    overrides = {
        "INTEL/2732A": _split_entry(["2732A", "M2732A"]),
        "INTEL/M2732A": _split_entry(["M2732A"]),
    }
    with pytest.raises(ValueError) as exc:
        build_db.alias_partitions(overrides, "INTEL", _SPLIT_ROW)
    assert "M2732A" in str(exc.value), exc.value


def test_split_that_takes_every_alias_raises():
    overrides = {"INTEL/2732A": _split_entry(sorted(_SPLIT_ROW))}
    with pytest.raises(ValueError) as exc:
        build_db.alias_partitions(overrides, "INTEL", _SPLIT_ROW)
    assert "every alias" in str(exc.value), exc.value


def test_unconsumed_split_key_is_still_caught_after_the_loop():
    overrides = {"INTEL/2732A": _split_entry(["2732A"])}
    consumed = set()
    for part in build_db.alias_partitions(overrides, "NOBODY", ["NOTHING"]):
        build_db.apply_datasheet_override(
            overrides, "NOBODY", set(part), _decoded(), consumed_keys=consumed
        )
    with pytest.raises(ValueError) as exc:
        build_db.check_all_override_keys_consumed(overrides, consumed)
    assert "INTEL/2732A" in str(exc.value), exc.value


@pytest.mark.parametrize(
    "split",
    [[], "2732A", ["M2732A", "2732A"], ["2732A", "2732A"], ["2732A", ""], ["M2732A"]],
)
def test_malformed_split_is_refused_at_load(tmp_path, split):
    override_file = tmp_path / "overrides.json"
    override_file.write_text(
        json.dumps({"INTEL/2732A": _split_entry(split)}), encoding="utf-8"
    )
    with pytest.raises(ValueError) as exc:
        build_db.load_datasheet_overrides(str(override_file))
    message = str(exc.value)
    assert "INTEL/2732A" in message, message
    assert "split" in message, message


def test_well_formed_split_loads(tmp_path):
    override_file = tmp_path / "overrides.json"
    override_file.write_text(
        json.dumps({"INTEL/2732A": _split_entry(["2732A", "M2732A"])}),
        encoding="utf-8",
    )
    result = build_db.load_datasheet_overrides(str(override_file))
    assert result["INTEL/2732A"]["split"] == ["2732A", "M2732A"], result


_DATASHEET_OVERRIDES_FILE = Path(
    os.environ.get(
        "FIRESTARTER_DATASHEET_OVERRIDES_FILE",
        str(_APP_ROOT / "tools" / "datasheet_overrides.json"),
    )
)


_MBM27C4001_ALIAS_SET = {"MBM27C4001"}


def test_mbm27c4001_noop_entry_raises():
    overrides = {
        "FUJITSU/MBM27C4001": {
            "datasheet": "datasheets/MBM27C4001.pdf",
            "note": "test fixture: MBM27C4001's own datasheet confirms 100 is already correct",
            "fields": {"programming.pulse_duration_us": {"was": 100, "is": 100}},
        }
    }
    decoded = _decoded()
    decoded["programming.pulse_duration_us"] = 100
    with pytest.raises(ValueError) as exc:
        build_db.apply_datasheet_override(
            overrides, "FUJITSU", _MBM27C4001_ALIAS_SET, decoded
        )
    message = str(exc.value)
    assert "FUJITSU/MBM27C4001" in message, message
    assert "programming.pulse_duration_us" in message, message
    assert "100" in message, message


class TestShippedOverrideFileContract:
    def test_shipped_file_parses(self):
        with open(_DATASHEET_OVERRIDES_FILE, encoding="utf-8") as f:
            data = json.load(f)
        assert isinstance(data, dict), type(data)

    def test_shipped_file_loads(self):
        assert build_db.load_datasheet_overrides(str(_DATASHEET_OVERRIDES_FILE))


@pytest.mark.parametrize(
    "datasheet",
    [None, "", 7, "/datasheets/X1.pdf", "datasheets", "datasheets/../X1.pdf", "X1.pdf"],
)
def test_malformed_citation_raises(tmp_path, datasheet):
    override_file = tmp_path / "overrides.json"
    fields = {"electrical.vpp_mv": {"was": 18000, "is": 25000}}
    override_file.write_text(
        json.dumps({_ROW_KEY: {"datasheet": datasheet, "fields": fields}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="citation"):
        build_db.load_datasheet_overrides(str(override_file))


_HELD_ROW_KEY = "EXEL/XL2804A"
_HELD_ALIAS_SET = {"XL2804A"}
_HELD_FIELDS = {"electrical.vdd_mv": {"was": 1800, "is": 5000}}


class TestHeldEntryIsLoadBearing:
    """The emitted value is the `is` value of the entry, not a value that the
    decode happens to have."""

    def test_held_entry_writes_its_is_value(self):
        overrides = {_HELD_ROW_KEY: {"fields": dict(_HELD_FIELDS)}}
        decoded = _decoded()
        decoded["electrical.vdd_mv"] = 1800
        build_db.apply_datasheet_override(overrides, "EXEL", _HELD_ALIAS_SET, decoded)
        assert decoded["electrical.vdd_mv"] == 5000, decoded

    def test_mutated_is_value_is_what_gets_emitted(self):
        overrides = {
            _HELD_ROW_KEY: {"fields": {"electrical.vdd_mv": {"was": 1800, "is": 4200}}}
        }
        decoded = _decoded()
        decoded["electrical.vdd_mv"] = 1800
        build_db.apply_datasheet_override(overrides, "EXEL", _HELD_ALIAS_SET, decoded)
        assert decoded["electrical.vdd_mv"] == 4200, decoded

    def test_stale_was_against_a_non_matching_decode_raises(self):
        overrides = {_HELD_ROW_KEY: {"fields": dict(_HELD_FIELDS)}}
        decoded = _decoded()
        decoded["electrical.vdd_mv"] = 5500
        with pytest.raises(ValueError) as exc:
            build_db.apply_datasheet_override(
                overrides, "EXEL", _HELD_ALIAS_SET, decoded
            )
        message = str(exc.value)
        assert "1800" in message, message
        assert "5500" in message, message


_DB = json.loads(
    (_APP_ROOT / "firestarter" / "data" / "chip_database.json").read_text(
        encoding="utf-8"
    )
)
_OVERRIDES = json.loads(
    (_APP_ROOT / "tools" / "datasheet_overrides.json").read_text(encoding="utf-8")
)


def _shipped_rows(key):
    """The shipped rows that an override entry writes: the row of its split
    names, else every row of the manufacturer that carries its name."""
    manufacturer, alias = key.split("/", 1)
    entry = _OVERRIDES[key]
    rows = _DB[manufacturer]
    if "split" in entry:
        return [
            r for r in rows if set(r["part_number"].split(",")) == set(entry["split"])
        ]
    return [r for r in rows if alias in r["part_number"].split(",")]


@pytest.mark.parametrize("key", sorted(_OVERRIDES))
def test_shipped_database_carries_every_override_value(key):
    rows = _shipped_rows(key)
    assert len(rows) == 1, (key, [r["part_number"] for r in rows])
    for path, change in _OVERRIDES[key]["fields"].items():
        section, field = path.split(".", 1)
        assert rows[0][section][field] == change["is"], (key, path, rows[0])


def test_split_names_leave_the_row_and_the_rest_keep_the_decode():
    """The FAIRCHILD NM27C020 split takes only its own name. The names left
    on the row keep the decoded pulse width."""
    entry = _OVERRIDES["FAIRCHILD/NM27C020"]
    pulse = entry["fields"]["programming.pulse_duration_us"]
    rest = [
        r
        for r in _DB["FAIRCHILD"]
        if {"NM27LV020", "NM27P020"} & set(r["part_number"].split(","))
    ]
    assert len(rest) == 1, rest
    assert "NM27C020" not in rest[0]["part_number"].split(","), rest
    assert rest[0]["programming"]["pulse_duration_us"] == pulse["was"], rest
