"""
Tests for tools/software_chip_erase.json and its loader in tools/build_db.py.

`tools/` is outside ruff, mypy and coverage. The `from tools import build_db`
import puts the loader's refusals under CI. The host rule that reads the fact
is tested in test_eeprom28c_erase_gate.py.
"""

import json

import pytest

from tools import build_db


def _row(part_number="B", **extra):
    return {
        "part_number": part_number,
        "programming": {"software_chip_erase": True},
        **extra,
    }


def _write(tmp_path, data):
    path = tmp_path / "software_chip_erase.json"
    path.write_text(json.dumps(data))
    return str(path)


def test_well_formed_file_loads(tmp_path):
    path = _write(tmp_path, {"A": [_row("B"), _row("C,C2")]})
    assert set(build_db.load_software_chip_erase(path)) == {("A", "B"), ("A", "C,C2")}


def test_unsorted_rows_raise(tmp_path):
    path = _write(tmp_path, {"A": [_row("C"), _row("B")]})
    with pytest.raises(ValueError, match="ascending order"):
        build_db.load_software_chip_erase(path)


@pytest.mark.parametrize(
    "row,match",
    [
        (_row(note="x"), "unknown keys"),
        (
            {"part_number": "B", "programming": {"software_chip_erase": False}},
            "not true",
        ),
        ({"part_number": "B", "programming": {"software_chip_erase": 1}}, "not true"),
        ({"part_number": "B", "electrical": {"type": "EEPROM"}}, "unknown keys"),
    ],
)
def test_malformed_row_raises(tmp_path, row, match):
    path = _write(tmp_path, {"A": [row]})
    with pytest.raises(ValueError, match=match):
        build_db.load_software_chip_erase(path)


@pytest.mark.parametrize("algorithm", [0x05, 0x06, 0x07, 0x10])
def test_row_on_another_protocol_raises(algorithm):
    with pytest.raises(ValueError, match="protocol 0x0D only"):
        build_db.apply_software_chip_erase(
            {("A", "B"): _row()}, "A", ["B"], {"algorithm": algorithm}, set()
        )


def test_matching_row_sets_the_fact_and_is_used():
    used: set[tuple[str, str]] = set()
    programming = {"algorithm": 0x0D}
    build_db.apply_software_chip_erase(
        {("A", "B,B2"): _row("B,B2")}, "A", ["B", "B2"], programming, used
    )
    assert programming["software_chip_erase"] is True
    assert used == {("A", "B,B2")}


def test_a_row_the_file_does_not_name_is_unchanged():
    programming = {"algorithm": 0x0D}
    build_db.apply_software_chip_erase(
        {("A", "B"): _row()}, "A", ["C"], programming, set()
    )
    assert "software_chip_erase" not in programming


def test_unused_row_raises():
    with pytest.raises(ValueError, match="A/B"):
        build_db.check_all_rows_used(
            {("A", "B"): _row()}, set(), "software_chip_erase.json"
        )
