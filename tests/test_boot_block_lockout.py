"""
Tests for the boot block lockout: tools/boot_block_lockout.json, its loader in
tools/build_db.py, and the FLAG_BOOT_BLOCK_LOCKOUT bit that the host derives
from the emitted `boot_block_lockout` fact.

`tools/` is outside ruff, mypy and coverage. The `from tools import build_db`
import puts the loader's refusals under CI.
"""

import json

import pytest

from firestarter.command_codec import encode_command
from firestarter.constants import FLAG_BOOT_BLOCK_LOCKOUT
from tools import build_db

from .plan_corpus import REAL_DB


def _row(part_number="B", value=True, **extra):
    return {
        "part_number": part_number,
        "programming": {"boot_block_lockout": value},
        **extra,
    }


def _write(tmp_path, data):
    path = tmp_path / "boot_block_lockout.json"
    path.write_text(json.dumps(data))
    return str(path)


def test_well_formed_file_loads(tmp_path):
    path = _write(tmp_path, {"A": [_row("B"), _row("C,C2")]})
    assert set(build_db.load_boot_block_lockout(path)) == {("A", "B"), ("A", "C,C2")}


def test_unsorted_rows_raise(tmp_path):
    path = _write(tmp_path, {"A": [_row("C"), _row("B")]})
    with pytest.raises(ValueError, match="ascending order"):
        build_db.load_boot_block_lockout(path)


@pytest.mark.parametrize(
    "row,match",
    [
        (_row(note="x"), "unknown keys"),
        (_row(value=False), "not true"),
        (_row(value=1), "not true"),
        ({"part_number": "B", "electrical": {"vpp_mv": 0}}, "unknown keys"),
    ],
)
def test_malformed_row_raises(tmp_path, row, match):
    path = _write(tmp_path, {"A": [row]})
    with pytest.raises(ValueError, match=match):
        build_db.load_boot_block_lockout(path)


@pytest.mark.parametrize("algorithm", [0x06, 0x07, 0x0D])
def test_row_on_another_protocol_raises(algorithm):
    with pytest.raises(ValueError, match="protocol 0x05 only"):
        build_db.apply_boot_block_lockout(
            {("A", "B"): _row()}, "A", ["B"], {"algorithm": algorithm}, set()
        )


def test_matching_row_sets_the_fact_and_is_used():
    used: set[tuple[str, str]] = set()
    programming = {"algorithm": 0x05}
    build_db.apply_boot_block_lockout(
        {("A", "B,B2"): _row("B,B2")}, "A", ["B", "B2"], programming, used
    )
    assert programming["boot_block_lockout"] is True
    assert used == {("A", "B,B2")}


def test_unused_row_raises():
    with pytest.raises(ValueError, match="A/B"):
        build_db.check_all_rows_used(
            {("A", "B"): _row()}, set(), "boot_block_lockout.json"
        )


def test_the_shipped_entries_are_exactly_the_0x05_rows_with_the_flag():
    cited = set(build_db.load_boot_block_lockout(build_db.BOOT_BLOCK_LOCKOUT_FILE))
    assert cited
    found = set()
    for mfg, chips in REAL_DB.proms.items():
        for chip in chips:
            if chip["programming"]["algorithm"] != 0x05:
                assert "boot_block_lockout" not in chip["programming"]
                continue
            lockout = chip["programming"].get("boot_block_lockout", False)
            wire = REAL_DB.convert_to_programmer(REAL_DB.map_chip_record(chip, mfg))
            name = f"{mfg}/{chip['part_number']}"
            assert bool(wire["flags"] & FLAG_BOOT_BLOCK_LOCKOUT) == lockout, name
            if lockout:
                assert (mfg, chip["part_number"]) in cited, name
                found.add((mfg, chip["part_number"]))
    assert found == cited


@pytest.mark.parametrize("name", ["AT29C010A", "AT29C040A", "W29C020C", "W29C040"])
def test_boot_block_part_encodes_the_flag(name):
    wire = REAL_DB.convert_to_programmer(REAL_DB.get_eprom(name))
    assert wire["flags"] & FLAG_BOOT_BLOCK_LOCKOUT
    frame = encode_command({**wire, "cmd": 2})
    assert int.from_bytes(frame[3:5], "big") & FLAG_BOOT_BLOCK_LOCKOUT


@pytest.mark.parametrize("name", ["AT29C256", "AT29C512", "SST29EE010", "W29EE011"])
def test_part_without_boot_blocks_has_no_flag(name):
    """Such a part defines only 00000h and 00001h in product-ID mode."""
    wire = REAL_DB.convert_to_programmer(REAL_DB.get_eprom(name))
    assert not wire["flags"] & FLAG_BOOT_BLOCK_LOCKOUT
