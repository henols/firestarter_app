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
from firestarter.constants import (
    FLAG_MARGIN_MODE,
    MARGIN_MODE_RAIL_MV,
    MARGIN_MODE_RAIL_TOLERANCE_MV,
)
from firestarter.messages import CATALOG, MSG_ERR_BAD_COMMAND
from tools import build_db

from .plan_corpus import REAL_DB

_GOOD_ENTRY = {"datasheet": "datasheets/M27C512.pdf", "page": 15}


def _write(tmp_path, data):
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    path = tools_dir / "margin_mode.json"
    path.write_text(json.dumps(data))
    return str(path)


def test_well_formed_file_loads(tmp_path):
    path = _write(tmp_path, {"A/B": _GOOD_ENTRY, "A/C": _GOOD_ENTRY})
    assert set(build_db.load_margin_mode(path)) == {"A/B", "A/C"}


def test_unsorted_keys_raise(tmp_path):
    path = _write(tmp_path, {"A/C": _GOOD_ENTRY, "A/B": _GOOD_ENTRY})
    with pytest.raises(ValueError, match="ascending order"):
        build_db.load_margin_mode(path)


@pytest.mark.parametrize(
    "entry,match",
    [
        ({"datasheet": "datasheets/x.pdf"}, "exactly the keys"),
        ({**_GOOD_ENTRY, "note": "x"}, "exactly the keys"),
        ({**_GOOD_ENTRY, "datasheet": "/datasheets/x.pdf"}, "citation"),
        ({**_GOOD_ENTRY, "page": 0}, "positive integer"),
        ({**_GOOD_ENTRY, "page": "15"}, "positive integer"),
    ],
)
def test_malformed_entry_raises(tmp_path, entry, match):
    path = _write(tmp_path, {"A/B": entry})
    with pytest.raises(ValueError, match=match):
        build_db.load_margin_mode(path)


@pytest.mark.parametrize("algorithm", [0x0B, 0x0D, 0x06])
def test_entry_on_another_protocol_raises(algorithm):
    with pytest.raises(ValueError, match="0x07 and 0x08 only"):
        build_db.apply_margin_mode(
            {"A/B": _GOOD_ENTRY}, "A", {"B"}, {"algorithm": algorithm}, set()
        )


@pytest.mark.parametrize("algorithm", [0x07, 0x08])
def test_matching_entry_sets_the_fact_and_is_consumed(algorithm):
    consumed: set[str] = set()
    programming = {"algorithm": algorithm}
    build_db.apply_margin_mode(
        {"A/B": _GOOD_ENTRY}, "A", {"B", "B2"}, programming, consumed
    )
    assert programming["margin_mode"] is True
    assert consumed == {"A/B"}


def test_unmatched_entry_raises():
    with pytest.raises(ValueError, match="dead MARGIN MODE entry"):
        build_db.check_all_margin_mode_keys_consumed({"A/B": _GOOD_ENTRY}, set())


def test_the_shipped_entries_are_exactly_the_rows_with_the_fact():
    cited = set(build_db.load_margin_mode(build_db.MARGIN_MODE_FILE))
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
            # The database keeps the datasheet VPP; the wire asks for the rail
            # value that is in the VPP range and in the VID range.
            assert chip["electrical"]["vpp_mv"] == 13000, name
            assert wire["vpp_mv"] == MARGIN_MODE_RAIL_MV, name
            keys = {
                f"{mfg}/{alias.strip()}" for alias in chip["part_number"].split(",")
            }
            assert keys & cited, name
            found |= keys & cited
    assert found == cited


@pytest.mark.parametrize("name", ["M27C512@ST", "M27C801@ST"])
def test_margin_mode_part_encodes_the_flag_and_the_rail(name):
    wire = REAL_DB.convert_to_programmer(REAL_DB.get_eprom(name))
    assert wire["flags"] & FLAG_MARGIN_MODE
    assert wire["vpp_mv"] == MARGIN_MODE_RAIL_MV
    frame = encode_command({**wire, "cmd": 2})
    assert int.from_bytes(frame[3:5], "big") & FLAG_MARGIN_MODE


@pytest.mark.parametrize("name", ["M27C512@ST", "M27C801@ST"])
def test_rail_target_of_a_margin_mode_part_is_the_firmware_window(name):
    target = rail_target(name, db=REAL_DB)
    assert target is not None
    assert target.target_mv == MARGIN_MODE_RAIL_MV
    assert target.low_mv == MARGIN_MODE_RAIL_MV - MARGIN_MODE_RAIL_TOLERANCE_MV
    assert target.high_mv == MARGIN_MODE_RAIL_MV + MARGIN_MODE_RAIL_TOLERANCE_MV


def test_flags_refusal_tells_the_operator_to_update_the_firmware():
    text = format_message(MSG_ERR_BAD_COMMAND, [2], CATALOG[MSG_ERR_BAD_COMMAND])
    assert text is not None
    assert text.startswith("Command refused: an undefined flag bit is set")
    assert "fw --install" in text
