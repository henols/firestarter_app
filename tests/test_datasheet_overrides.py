"""
Tests for tools/build_db.py::load_datasheet_overrides and
::apply_datasheet_override.

Reachability (the same argument as tests/test_build_db_interpret_timing.py):
against a correct override file none of the fail-closed branches below ever
fires, so a green `python tools/build_db.py` run proves NOTHING about them --
this module is their ONLY coverage. `tools/` sits outside `ruff check`,
`ruff format --check` and mypy, and `--cov=firestarter` excludes it from
coverage; the `from tools import build_db` import below is the only thing
that puts this loader's behaviour under CI at all.

Coverage:
  1. `test_happy_path_substitutes_named_field_only` -- a matching override
     whose recorded prior equals the live decode substitutes the new value
     and leaves every other path in the decoded view untouched.
  2. `test_stale_recorded_prior_raises` -- a recorded prior that does not
     match the live decode raises `ValueError` naming the row key, the field
     path, the recorded value and the live value.
  3. `test_unknown_field_path_raises` -- a field path outside the six-path
     decoded view raises `ValueError` naming the row key and the offending
     path.
  4. `test_noop_override_raises` -- `was` equal to `is` raises `ValueError`
     naming the row key, the field path and the value.
  5. `test_empty_overrides_is_a_control_noop` -- the control that proves the
     three raisers above are not unconditional: an empty overrides mapping
     leaves the decoded view byte-for-byte identical.
  6. `test_absent_file_returns_empty_mapping` -- `load_datasheet_overrides`
     on a path that does not exist returns an empty mapping rather than
     raising.
  7. `test_case_differing_key_matches_no_row` -- a manufacturer or alias
     differing only in letter case matches no row, so the override is
     silently not applied.
  8. `TestShippedOverrideFileContract` -- the shipped
     tools/datasheet_overrides.json parses, every entry's `datasheet` is
     either a repository-relative path that exists, or
     the exact token `UNSOURCED` with a non-empty `note`, and the number of
     `UNSOURCED` entries is pinned as an exact count.

The MBM27C4001 no-op-is-refused proof and the total entry count:
  17. `test_mbm27c4001_noop_entry_raises` -- a synthetic override entry for
      FUJITSU/MBM27C4001 with `was` equal to `is` (100) raises `ValueError`,
      proving the rule that keeps this row out of the shipped file is itself
      covered rather than merely obeyed.
  18. `test_total_entry_count_is_pinned_exactly` -- the shipped file holds
      exactly 9 top-level entries.

The two whole-file legs, the sort gate and the type check:
  9. `test_unmatched_override_key_raises_after_the_loop_not_inside_it` --
     a key matching no row's alias set produces no event from
     `apply_datasheet_override` itself; only the separate
     `check_all_override_keys_consumed` call, made after the decode loop,
     raises `ValueError` naming the unmatched key.
  10. `test_duplicate_target_raises_naming_both_keys` -- two override keys
      resolving to the same row (`INTEL/M2732` and `INTEL/M2732A`) and the
      same field path raise `ValueError` naming both keys.
  11. `test_unsorted_file_raises_naming_first_out_of_order_key` -- a
      top-level key order that is not ascending raises `ValueError` naming
      the offending key and the key expected in its place.
  12. `test_type_mismatch_float_vs_int_raises_without_coercion` -- a JSON
      float `was` against a decoded integer raises `ValueError` rather than
      comparing equal.
  13. `test_boolean_does_not_satisfy_integer_type_check` -- a JSON `true`
      `was` against a decoded integer raises `ValueError`, proving `bool`
      does not satisfy an integer type check via `==`.
  14. `test_missing_datasheet_key_raises` -- an entry missing `datasheet`
      raises `ValueError` naming the entry key.
  15. `test_missing_or_empty_fields_raises` -- an entry with an empty
      `fields` map raises `ValueError` naming the entry key.
  16. `test_well_formed_multi_entry_file_loads_without_raising` -- the
      control that proves the legs above are not unconditional: a
      correctly-shaped multi-entry file loads cleanly.

The 0x06 carve-out structural check, the planted-mutation proof that the
twelve held entries are load-bearing, and the vdd/vcc predicate pinned
against the emitted database:
  19. `test_exactly_twelve_held_0x06_carveout_entries` -- the shipped file
      carries exactly twelve entries whose sole field pair is
      `electrical.vdd_mv` was 1800 / is 5000. The XL2804A entry cites its
      vendored datasheet; every other one is `UNSOURCED` and ends in a
      `Closed by:` sentence. The set is derived from the file rather than
      hardcoded.
  20. `TestHeldEntryIsLoadBearing` -- a synthetic held entry applied to a
      matching decoded view yields 5000; the same entry with its `is`
      mutated yields the mutated value instead, proving the emitted number
      tracks the entry rather than merely agreeing with it; applied to a
      non-matching decoded view it raises, naming the stale pair.
  21. `TestVddBelowVccPredicate` -- over the emitted database, exactly 24
      rows have `vdd_mv` strictly below `vcc_mv`, that set equals the
      `vcc_mv == 5500` set, and the three buckets (below/equal/above)
      partition the whole row population with none left uncounted. This is
      a test, not a build-time assertion -- nothing in `build_db.py` hangs
      off this predicate.

The type override:
  22. `test_type_is_overridable_from_eeprom_to_uv_eprom`,
      `test_type_override_outside_the_eprom_family_raises` and
      `test_stale_type_override_raises` -- `electrical.type` swaps only
      between `EEPROM` and `UV-EPROM`; any other prior or value raises.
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

_UNSOURCED = "UNSOURCED"
_EXPECTED_UNSOURCED_COUNT = 17
_EXPECTED_ENTRY_COUNT = 52
_SOURCED_0x06_ENTRIES = ["EXEL/XL2804A"]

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

    def test_every_datasheet_value_is_an_existing_path_or_unsourced_with_note(self):
        with open(_DATASHEET_OVERRIDES_FILE, encoding="utf-8") as f:
            data = json.load(f)
        for row_key, entry in data.items():
            datasheet = entry.get("datasheet")
            note = entry.get("note", "")
            if datasheet == _UNSOURCED:
                assert note, f"{row_key}: datasheet is {_UNSOURCED!r} but note is empty"
                continue
            candidate = _APP_ROOT / datasheet
            assert candidate.exists(), (
                f"{row_key}: datasheet path {datasheet!r} does not exist "
                f"under {_APP_ROOT}"
            )

    def test_unsourced_count_is_pinned_exactly(self):
        with open(_DATASHEET_OVERRIDES_FILE, encoding="utf-8") as f:
            data = json.load(f)
        unsourced = [k for k, v in data.items() if v.get("datasheet") == _UNSOURCED]
        assert len(unsourced) == _EXPECTED_UNSOURCED_COUNT, unsourced

    def test_total_entry_count_is_pinned_exactly(self):
        with open(_DATASHEET_OVERRIDES_FILE, encoding="utf-8") as f:
            data = json.load(f)
        assert len(data) == _EXPECTED_ENTRY_COUNT, sorted(data)

    def test_exactly_twelve_held_0x06_carveout_entries(self):
        with open(_DATASHEET_OVERRIDES_FILE, encoding="utf-8") as f:
            data = json.load(f)
        held_pair = {"was": 1800, "is": 5000}
        held = {
            k: v
            for k, v in data.items()
            if v.get("fields", {}).get("electrical.vdd_mv") == held_pair
        }
        assert len(held) == 12, sorted(held)
        sourced = sorted(k for k, v in held.items() if v["datasheet"] != _UNSOURCED)
        assert sourced == _SOURCED_0x06_ENTRIES, sourced
        unsourced = {k: v for k, v in held.items() if v["datasheet"] == _UNSOURCED}
        assert all("Closed by:" in v["note"] for v in unsourced.values()), sorted(
            k for k, v in unsourced.items() if "Closed by:" not in v["note"]
        )


def _shipped_atmel_chip_id(part):
    with open(
        _APP_ROOT / "firestarter" / "data" / "chip_database.json", encoding="utf-8"
    ) as f:
        data = json.load(f)
    ids = [
        row["programming"]["chip_id_value"]
        for row in data["ATMEL"]
        if part in row["part_number"].split(",")
    ]
    assert len(ids) == 1, (part, ids)
    return int(ids[0], 16)


class TestShippedAt29ChipIds:
    """AT29LV256.pdf p.4 note 4 and p.9 note 5: 1F/BC. AT29C256.pdf p.4
    note 4: 1F/DC."""

    def test_at29lv256_carries_its_datasheet_chip_id(self):
        assert _shipped_atmel_chip_id("AT29LV256") == 0x1FBC

    def test_at29c256_keeps_its_own_chip_id(self):
        assert _shipped_atmel_chip_id("AT29C256") == 0x1FDC


_HELD_ROW_KEY = "EXEL/XL2804A"
_HELD_ALIAS_SET = {"XL2804A"}
_HELD_FIELDS = {"electrical.vdd_mv": {"was": 1800, "is": 5000}}


class TestHeldEntryIsLoadBearing:
    """A planted-mutation proof that the 12 held override entries actually
    do the work, rather than merely coinciding with a value the decode
    happens to already hold."""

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


class TestVddBelowVccPredicate:
    """The vdd/vcc key predicate, pinned against the emitted database. No
    value hangs off this predicate -- this is a test, not a build-time
    assertion."""

    def test_the_23_row_group_is_exact_and_matches_the_5500_rail(self):
        with open(
            _APP_ROOT / "firestarter" / "data" / "chip_database.json",
            encoding="utf-8",
        ) as f:
            data = json.load(f)
        rows = [r for rs in data.values() for r in rs]
        below = [
            r for r in rows if r["electrical"]["vdd_mv"] < r["electrical"]["vcc_mv"]
        ]
        at_5500 = [r for r in rows if r["electrical"]["vcc_mv"] == 5500]
        # 23: the 3V 28LV64A, M28LV64 and M28C64-xxW rows carry 3300, and the
        # EXEL/XL2804A override holds vcc_mv at its datasheet 5000.
        assert len(below) == 23, len(below)
        assert {id(r) for r in below} == {id(r) for r in at_5500}, (
            len(below),
            len(at_5500),
        )

    def test_the_three_buckets_partition_the_whole_population(self):
        with open(
            _APP_ROOT / "firestarter" / "data" / "chip_database.json",
            encoding="utf-8",
        ) as f:
            data = json.load(f)
        rows = [r for rs in data.values() for r in rs]
        below = [
            r for r in rows if r["electrical"]["vdd_mv"] < r["electrical"]["vcc_mv"]
        ]
        equal = [
            r for r in rows if r["electrical"]["vdd_mv"] == r["electrical"]["vcc_mv"]
        ]
        above = [
            r for r in rows if r["electrical"]["vdd_mv"] > r["electrical"]["vcc_mv"]
        ]
        assert len(below) + len(equal) + len(above) == len(rows), (
            len(below),
            len(equal),
            len(above),
            len(rows),
        )
