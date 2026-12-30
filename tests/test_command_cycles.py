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

_GOOD_ENTRY = {
    "datasheet": "datasheets/Memory_Datasheets/17/A29010.pdf",
    "page": 11,
    "unlock_addresses": [0x555, 0x2AA],
}


def _write(tmp_path, data):
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    path = tools_dir / "command_cycles.json"
    path.write_text(json.dumps(data))
    return str(path)


def _entry(**changes):
    return {**_GOOD_ENTRY, "datasheet": "datasheets/x.pdf", **changes}


def test_well_formed_file_loads(tmp_path):
    path = _write(tmp_path, {"A/B": _entry(), "A/C": _entry()})
    assert set(build_db.load_command_cycles(path)) == {"A/B", "A/C"}


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        build_db.load_command_cycles(str(tmp_path / "absent.json"))


def test_unsorted_keys_raise(tmp_path):
    path = _write(tmp_path, {"A/C": _entry(), "A/B": _entry()})
    with pytest.raises(ValueError, match="ascending order"):
        build_db.load_command_cycles(path)


@pytest.mark.parametrize(
    "entry,match",
    [
        ({"datasheet": "datasheets/x.pdf", "page": 1}, "exactly the keys"),
        (_entry(datasheet="/datasheets/x.pdf"), "citation"),
        (_entry(page=0), "positive integer"),
        (_entry(page="11"), "positive integer"),
        (_entry(unlock_addresses=[0x5555, 0x2AAA]), "only pair"),
        (_entry(unlock_addresses=[0x555, 0xAAA]), "only pair"),
    ],
)
def test_malformed_entry_raises(tmp_path, entry, match):
    path = _write(tmp_path, {"A/B": entry})
    with pytest.raises(ValueError, match=match):
        build_db.load_command_cycles(path)


def test_entry_on_another_protocol_raises():
    consumed: set[str] = set()
    with pytest.raises(ValueError, match="protocol 0x06 only"):
        build_db.apply_command_cycles(
            {"A/B": _GOOD_ENTRY}, "A", {"B"}, {"algorithm": 0x05}, consumed
        )


def test_matching_entry_sets_the_fact_and_is_consumed():
    consumed: set[str] = set()
    programming = {"algorithm": 0x06}
    build_db.apply_command_cycles(
        {"A/B": _GOOD_ENTRY}, "A", {"B", "B2"}, programming, consumed
    )
    assert programming["unlock_addresses"] == [0x555, 0x2AA]
    assert consumed == {"A/B"}


def test_unmatched_entry_raises():
    with pytest.raises(ValueError, match="dead command-cycle entry"):
        build_db.check_all_command_cycle_keys_consumed({"A/B": _GOOD_ENTRY}, set())


def test_the_shipped_entries_are_exactly_the_rows_with_the_fact():
    cited = set(build_db.load_command_cycles(build_db.COMMAND_CYCLES_FILE))
    assert cited
    found = set()
    for mfg, chips in REAL_DB.proms.items():
        for chip in chips:
            addresses = chip["programming"].get("unlock_addresses")
            wire = REAL_DB.convert_to_programmer(REAL_DB.map_chip_record(chip, mfg))
            name = f"{mfg}/{chip['part_number']}"
            assert bool(wire["flags"] & FLAG_UNLOCK_555) == (addresses is not None), (
                name
            )
            if addresses is None:
                continue
            assert addresses == [0x555, 0x2AA], name
            assert chip["programming"]["algorithm"] == 0x06, name
            keys = {
                f"{mfg}/{alias.strip()}" for alias in chip["part_number"].split(",")
            }
            assert keys & cited, name
            found |= keys & cited
    assert found == cited
