"""
Tests for MARGIN MODE: tools/margin_mode.json, its loader in tools/build_db.py,
and the FLAG_MARGIN_MODE bit and 12.50 V rail target that the host derives from
the emitted `margin_mode` fact.

`tools/` is outside ruff, mypy and coverage. The `from tools import build_db`
import puts the loader's refusals under CI.
"""

import json

import pytest

from firestarter.api import rail_target
from firestarter.codec import format_message
from firestarter.command_codec import encode_command
from firestarter.constants import FLAG_MARGIN_MODE, MARGIN_MODE_RAIL_MV
from firestarter.messages import CATALOG, MSG_ERR_BAD_COMMAND
from tools import build_db

from .plan_corpus import REAL_DB


def _row(part_number="B", **extra):
    return {"part_number": part_number, "programming": {"margin_mode": True}, **extra}


def _write(tmp_path, data):
    path = tmp_path / "margin_mode.json"
    path.write_text(json.dumps(data))
    return str(path)


def _false_row(part_number="B"):
    return {"part_number": part_number, "programming": {"margin_mode": False}}


def test_well_formed_file_loads(tmp_path):
    path = _write(tmp_path, {"A": [_row("B"), _false_row("C,C2")]})
    assert set(build_db.load_margin_mode(path)) == {("A", "B"), ("A", "C,C2")}


def test_unsorted_rows_raise(tmp_path):
    path = _write(tmp_path, {"A": [_row("C"), _row("B")]})
    with pytest.raises(ValueError, match="ascending order"):
        build_db.load_margin_mode(path)


@pytest.mark.parametrize(
    "row,match",
    [
        (_row(note="x"), "unknown keys"),
        ({"part_number": "B", "programming": {"margin_mode": 1}}, "not true or false"),
        (
            {"part_number": "B", "programming": {"margin_mode": "no"}},
            "not true or false",
        ),
        ({"part_number": "B", "electrical": {"vpp_mv": 12500}}, "unknown keys"),
    ],
)
def test_malformed_row_raises(tmp_path, row, match):
    path = _write(tmp_path, {"A": [row]})
    with pytest.raises(ValueError, match=match):
        build_db.load_margin_mode(path)


@pytest.mark.parametrize("row", [_row(), _false_row()])
@pytest.mark.parametrize("algorithm", [0x0B, 0x0D, 0x06])
def test_row_on_another_protocol_raises(algorithm, row):
    with pytest.raises(ValueError, match="0x07 and 0x08 only"):
        build_db.apply_margin_mode(
            {("A", "B"): row}, "A", ["B"], {"algorithm": algorithm}, set(), []
        )


@pytest.mark.parametrize("algorithm", [0x07, 0x08])
def test_matching_row_sets_the_fact_and_is_used(algorithm):
    used: set[tuple[str, str]] = set()
    programming = {"algorithm": algorithm}
    build_db.apply_margin_mode(
        {("A", "B,B2"): _row("B,B2")}, "A", ["B", "B2"], programming, used, []
    )
    assert programming["margin_mode"] is True
    assert used == {("A", "B,B2")}


@pytest.mark.parametrize("algorithm", [0x07, 0x08])
def test_false_row_is_used_and_sets_no_field(algorithm):
    used: set[tuple[str, str]] = set()
    programming = {"algorithm": algorithm, "chip_id_value": "0x0000208d"}
    undecided: list[tuple[str, str]] = []
    build_db.apply_margin_mode(
        {("A", "B"): _false_row()}, "A", ["B"], programming, used, undecided
    )
    assert "margin_mode" not in programming
    assert used == {("A", "B")}
    assert undecided == []


@pytest.mark.parametrize(
    "algorithm,chip_id,needs",
    [
        (0x07, "0x0000208d", True),
        (0x08, "0x00002061", True),
        (0x07, "0x00009b08", False),
        (0x07, "0x00000000", False),
        (0x07, None, False),
        (0x0D, "0x00002041", False),
    ],
)
def test_undecided_row_is_collected_only_for_an_st_chip_id(algorithm, chip_id, needs):
    programming = {"algorithm": algorithm, "chip_id_value": chip_id}
    undecided: list[tuple[str, str]] = []
    build_db.apply_margin_mode({}, "A", ["B"], programming, set(), undecided)
    assert "margin_mode" not in programming
    assert undecided == ([("A", "B")] if needs else [])


def test_undecided_rows_raise():
    build_db.check_margin_mode_decided([], "margin_mode.json")
    with pytest.raises(ValueError, match="A/B.*true or false"):
        build_db.check_margin_mode_decided([("A", "B")], "margin_mode.json")


def test_every_st_eprom_row_of_the_shipped_database_is_decided():
    decided = set(build_db.load_margin_mode(build_db.MARGIN_MODE_FILE))
    for mfg, chips in REAL_DB.proms.items():
        for chip in chips:
            if build_db.needs_margin_mode_decision(chip["programming"]):
                assert (mfg, chip["part_number"]) in decided, (mfg, chip)


def test_unused_row_raises():
    with pytest.raises(ValueError, match="A/B"):
        build_db.check_all_rows_used({("A", "B"): _row()}, set(), "margin_mode.json")


def test_the_shipped_true_entries_are_exactly_the_rows_with_the_fact():
    cited = {
        key
        for key, row in build_db.load_margin_mode(build_db.MARGIN_MODE_FILE).items()
        if row["programming"]["margin_mode"]
    }
    assert cited
    found = set()
    for mfg, chips in REAL_DB.proms.items():
        for chip in chips:
            margin = chip["programming"].get("margin_mode", False)
            name = f"{mfg}/{chip['part_number']}"
            record = REAL_DB.map_chip_record(chip, mfg)
            wire = REAL_DB.convert_to_programmer(record)
            assert bool(wire["flags"] & FLAG_MARGIN_MODE) == margin, name
            if not margin:
                assert wire["vpp_mv"] == chip["electrical"].get("vpp_mv", 0), name
                continue
            assert chip["programming"]["algorithm"] in (0x07, 0x08), name
            # The database keeps the chip VPP; the wire asks for the rail
            # value that is in the VPP range and in the VID range.
            assert chip["electrical"]["vpp_mv"] == 13000, name
            assert wire["vpp_mv"] == MARGIN_MODE_RAIL_MV, name
            assert (mfg, chip["part_number"]) in cited, name
            found.add((mfg, chip["part_number"]))
    assert found == cited


@pytest.mark.parametrize("name", ["M27C512@ST", "M27C801@ST"])
def test_margin_mode_part_encodes_the_flag_and_the_rail(name):
    wire = REAL_DB.convert_to_programmer(REAL_DB.get_eprom(name))
    assert wire["flags"] & FLAG_MARGIN_MODE
    assert wire["vpp_mv"] == MARGIN_MODE_RAIL_MV
    frame = encode_command({**wire, "cmd": 2})
    assert int.from_bytes(frame[3:5], "big") & FLAG_MARGIN_MODE


@pytest.mark.parametrize("name", ["M27C512@ST", "M27C801@ST"])
def test_rail_target_of_a_margin_mode_part_is_the_firmware_edge(name):
    target = rail_target(name, db=REAL_DB)
    assert target is not None
    assert target.target_mv == 12500
    assert target.low_mv == 12500
    assert target.high_mv == 12500


def test_flags_refusal_tells_the_operator_to_update_the_firmware():
    text = format_message(MSG_ERR_BAD_COMMAND, [2], CATALOG[MSG_ERR_BAD_COMMAND])
    assert text is not None
    assert text.startswith("Command refused: an undefined flag bit is set")
    assert "fw --install" in text
