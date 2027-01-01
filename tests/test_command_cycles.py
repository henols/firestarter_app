"""
Tests for the 0x06 command-cycle addresses: tools/command_cycles.json, its
loader in tools/build_db.py, and the FLAG_UNLOCK_555 bit that
`convert_to_programmer` derives from the emitted `unlock_addresses` fact.

`tools/` is outside ruff, mypy and coverage. The `from tools import build_db`
import puts the loader's refusals under CI.
"""

import json

import pytest

from firestarter.constants import FLAG_UNLOCK_555
from tools import build_db

from .plan_corpus import REAL_DB

_PAIR = [0x555, 0x2AA]


def _row(part_number="B", addresses=_PAIR, **extra):
    return {
        "part_number": part_number,
        "programming": {"unlock_addresses": addresses},
        **extra,
    }


def _write(tmp_path, data):
    path = tmp_path / "command_cycles.json"
    path.write_text(json.dumps(data))
    return str(path)


def test_well_formed_file_loads(tmp_path):
    path = _write(tmp_path, {"A": [_row("B"), _row("C,C2")]})
    assert set(build_db.load_command_cycles(path)) == {("A", "B"), ("A", "C,C2")}


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        build_db.load_command_cycles(str(tmp_path / "absent.json"))


def test_unsorted_rows_raise(tmp_path):
    path = _write(tmp_path, {"A": [_row("C"), _row("B")]})
    with pytest.raises(ValueError, match="ascending order"):
        build_db.load_command_cycles(path)


@pytest.mark.parametrize(
    "row,match",
    [
        (_row(datasheet="x.pdf"), "unknown keys"),
        ({"part_number": "B", "programming": {"margin_mode": True}}, "unknown fields"),
        (_row(addresses=[0x5555, 0x2AAA]), "only pair"),
        (_row(addresses=[0x555, 0xAAA]), "only pair"),
    ],
)
def test_malformed_row_raises(tmp_path, row, match):
    path = _write(tmp_path, {"A": [row]})
    with pytest.raises(ValueError, match=match):
        build_db.load_command_cycles(path)


def test_row_on_another_protocol_raises():
    with pytest.raises(ValueError, match="protocol 0x06 only"):
        build_db.apply_command_cycles(
            {("A", "B"): _row()}, "A", ["B"], {"algorithm": 0x05}, set()
        )


def test_matching_row_sets_the_fact_and_is_used():
    used: set[tuple[str, str]] = set()
    programming = {"algorithm": 0x06}
    build_db.apply_command_cycles(
        {("A", "B,B2"): _row("B,B2")}, "A", ["B", "B2"], programming, used
    )
    assert programming["unlock_addresses"] == _PAIR
    assert used == {("A", "B,B2")}


def test_row_of_other_names_sets_nothing():
    programming = {"algorithm": 0x06}
    build_db.apply_command_cycles(
        {("A", "B"): _row()}, "A", ["B", "B2"], programming, set()
    )
    assert "unlock_addresses" not in programming


def test_unused_row_raises():
    with pytest.raises(ValueError, match="A/B"):
        build_db.check_all_rows_used({("A", "B"): _row()}, set(), "command_cycles.json")


def test_the_shipped_entries_are_exactly_the_rows_with_the_fact():
    cited = set(build_db.load_command_cycles(build_db.COMMAND_CYCLES_FILE))
    assert cited
    found = set()
    for mfg, chips in REAL_DB.proms.items():
        for chip in chips:
            addresses = chip["programming"].get("unlock_addresses")
            wire = REAL_DB.convert_to_programmer(REAL_DB.map_chip_record(chip, mfg))
            name = f"{mfg}/{chip['part_number']}"
            if chip["programming"]["algorithm"] != 0x06:
                # On 0x05 the bit is FLAG_BOOT_BLOCK_LOCKOUT.
                assert addresses is None, name
                continue
            assert bool(wire["flags"] & FLAG_UNLOCK_555) == (addresses is not None), (
                name
            )
            if addresses is None:
                continue
            assert addresses == [0x555, 0x2AA], name
            assert chip["programming"]["algorithm"] == 0x06, name
            assert (mfg, chip["part_number"]) in cited, name
            found.add((mfg, chip["part_number"]))
    assert found == cited
