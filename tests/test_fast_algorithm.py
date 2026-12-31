"""
Tests for the datasheet programming algorithm: tools/fast_algorithm.json, its
loader in tools/build_db.py, the `fast_algorithm` value of
tools/extra_chips.json, and the algorithm code that the host sends in the
flags (eprom_rows.ALGORITHM_FLAG_MASK).

`tools/` is outside ruff, mypy and coverage. The `from tools import build_db`
import puts the loader's refusals under CI.
"""

import json

import pytest

from firestarter import eprom_rows, write_budget
from firestarter.command_codec import encode_command
from tools import build_db

from .plan_corpus import REAL_DB


def _row(part_number="B", name="x15_4x", **extra):
    return {
        "part_number": part_number,
        "programming": {"fast_algorithm": name},
        **extra,
    }


def _write(tmp_path, data):
    path = tmp_path / "fast_algorithm.json"
    path.write_text(json.dumps(data))
    return str(path)


def _code(flags):
    return (flags & eprom_rows.ALGORITHM_FLAG_MASK) >> eprom_rows.ALGORITHM_FLAG_SHIFT


def test_well_formed_file_loads(tmp_path):
    path = _write(tmp_path, {"A": [_row("B"), _row("C,C2", "x25_3x")]})
    assert set(build_db.load_fast_algorithm(path)) == {("A", "B"), ("A", "C,C2")}


@pytest.mark.parametrize(
    "row,match",
    [
        (_row(note="x"), "unknown keys"),
        (_row(name="x99_9x"), "is not one of"),
        ({"part_number": "B", "electrical": {"vpp_mv": 21000}}, "unknown keys"),
    ],
)
def test_malformed_row_raises(tmp_path, row, match):
    path = _write(tmp_path, {"A": [row]})
    with pytest.raises(ValueError, match=match):
        build_db.load_fast_algorithm(path)


@pytest.mark.parametrize("algorithm", [0x0B, 0x0D, 0x06])
def test_row_on_another_protocol_raises(algorithm):
    with pytest.raises(ValueError, match="0x07 and 0x08 only"):
        build_db.apply_fast_algorithm(
            {("A", "B"): _row()}, "A", ["B"], {"algorithm": algorithm}, set()
        )


@pytest.mark.parametrize("algorithm", [0x07, 0x08])
def test_matching_row_sets_the_fact_and_is_used(algorithm):
    used: set[tuple[str, str]] = set()
    programming = {"algorithm": algorithm}
    build_db.apply_fast_algorithm(
        {("A", "B,B2"): _row("B,B2", "x20_1x")}, "A", ["B", "B2"], programming, used
    )
    assert programming["fast_algorithm"] == "x20_1x"
    assert used == {("A", "B,B2")}


def test_unused_row_raises():
    with pytest.raises(ValueError, match="A/B"):
        build_db.check_all_rows_used({("A", "B"): _row()}, set(), "fast_algorithm.json")


@pytest.mark.parametrize(
    "programming,match",
    [
        ({"algorithm": 7, "fast_algorithm": "x99_9x"}, "is not one of"),
        ({"algorithm": 0x0B, "fast_algorithm": "x15_4x"}, "0x07 and 0x08 only"),
    ],
)
def test_check_refuses_a_bad_extra_chip_value(programming, match):
    with pytest.raises(ValueError, match=match):
        build_db.check_fast_algorithm("extra_chips.json: A/B", programming)


def test_the_rows_with_the_fact_send_its_code_and_no_other_row_does():
    cited = set(build_db.load_fast_algorithm(build_db.FAST_ALGORITHM_FILE))
    with open(build_db.EXTRA_CHIPS_FILE) as f:
        extra = {
            (mfg, row["part_number"])
            for mfg, rows in json.load(f).items()
            for row in rows
            if "fast_algorithm" in row["programming"]
        }
    found = set()
    for mfg, chips in REAL_DB.proms.items():
        for chip in chips:
            name = f"{mfg}/{chip['part_number']}"
            wire = REAL_DB.convert_to_programmer(REAL_DB.map_chip_record(chip, mfg))
            fact = chip["programming"].get("fast_algorithm")
            if fact is None:
                assert _code(wire["flags"]) == 0, name
                continue
            assert chip["programming"]["algorithm"] in (0x07, 0x08), name
            assert _code(wire["flags"]) == eprom_rows.ALGORITHMS[fact][0], name
            found.add((mfg, chip["part_number"]))
    assert found == cited | extra


@pytest.mark.parametrize(
    "name,algorithm",
    [("M5L2764K", "x15_4x"), ("2764A@INTEL", "x25_3x"), ("MBM27128", "x20_1x")],
)
def test_part_encodes_the_algorithm_code(name, algorithm):
    wire = REAL_DB.convert_to_programmer(REAL_DB.get_eprom(name))
    code = eprom_rows.ALGORITHMS[algorithm][0]
    assert _code(wire["flags"]) == code
    frame = encode_command({**wire, "cmd": 2})
    assert _code(int.from_bytes(frame[3:5], "big")) == code


def test_write_budget_counts_the_overprogram_pulses():
    # x15_4x: 15 pulses and one pulse of 4 x 15 widths: 75 ms per byte at 1 ms.
    flags = eprom_rows.ALGORITHMS["x15_4x"][0] << eprom_rows.ALGORITHM_FLAG_SHIFT
    assert write_budget.block_budget_s(0x07, 1000, 1024, flags) == 156
    # The row default: 25 pulses of 1 ms.
    assert write_budget.block_budget_s(0x07, 1000, 1024) == 54


def test_write_budget_ignores_the_field_on_0x0b():
    flags = eprom_rows.ALGORITHMS["x15_4x"][0] << eprom_rows.ALGORITHM_FLAG_SHIFT
    assert write_budget.block_budget_s(
        0x0B, 500, 1024, flags
    ) == write_budget.block_budget_s(0x0B, 500, 1024)
