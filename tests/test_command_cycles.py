"""
Tests for the 0x06 command-cycle addresses: tools/command_cycles.json, its
loader in tools/build_db.py, and the FLAG_UNLOCK_555 bit that
`convert_to_programmer` derives from the emitted `unlock_addresses` fact.

`tools/` is outside ruff, mypy and coverage. The `from tools import build_db`
import puts the loader's refusals under CI.
"""

import json

import pytest

from firestarter.constants import FLAG_CAN_ERASE, FLAG_UNLOCK_555
from tools import build_db

from .plan_corpus import REAL_DB

# The rows whose datasheets give 555h/2AAh command cycles.
_UNLOCK_555_ROWS = {
    ("AMIC", "A29002T"),
    ("AMIC", "A29002U"),
    ("AMIC", "A290021T"),
    ("AMIC", "A290021U"),
    ("AMIC", "A29010"),
    ("AMIC", "A29512"),
    ("SST", "SST29SF010"),
    ("SST", "SST29SF020"),
    ("SST", "SST29SF040"),
    ("SST", "SST29SF512"),
    ("SST", "SST29VF010"),
    ("SST", "SST29VF020"),
    ("SST", "SST29VF040"),
    ("SST", "SST29VF512"),
}

_GOOD_ENTRY = {
    "datasheet": "datasheets/Memory_Datasheets/17/A29010.pdf",
    "page": 11,
    "unlock_addresses": [0x555, 0x2AA],
}


def _write(tmp_path, data):
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir()
    (tmp_path / "datasheets").mkdir()
    (tmp_path / "datasheets" / "x.pdf").write_bytes(b"%PDF")
    path = tools_dir / "command_cycles.json"
    path.write_text(json.dumps(data))
    return str(path)


def _entry(**changes):
    return {**_GOOD_ENTRY, "datasheet": "datasheets/x.pdf", **changes}


def test_shipped_file_loads_and_names_only_the_cited_rows():
    cycles = build_db.load_command_cycles(build_db.COMMAND_CYCLES_FILE)
    named = {tuple(key.split("/", 1)) for key in cycles}
    assert named == _UNLOCK_555_ROWS


def test_emitted_database_carries_the_fact_on_the_cited_rows_only():
    found = set()
    for mfg, chips in REAL_DB.proms.items():
        for chip in chips:
            addresses = chip["programming"].get("unlock_addresses")
            if addresses is None:
                continue
            assert addresses == [0x555, 0x2AA]
            assert chip["programming"]["algorithm"] == 0x06
            found.add((mfg, chip["part_number"]))
    assert found == _UNLOCK_555_ROWS


@pytest.mark.parametrize("mfg,name", sorted(_UNLOCK_555_ROWS))
def test_cited_rows_send_flag_unlock_555(mfg, name):
    row = next(c for c in REAL_DB.proms[mfg] if c["part_number"] == name)
    wire = REAL_DB.convert_to_programmer(REAL_DB.map_chip_record(row, mfg))
    assert wire["flags"] == FLAG_CAN_ERASE | FLAG_UNLOCK_555


@pytest.mark.parametrize(
    "mfg,name",
    [("SST", "SST39SF040"), ("ALLIANCE", "AS29F002T"), ("AMIC", "A29040")],
)
def test_other_0x06_rows_keep_the_default_cycles(mfg, name):
    row = next(c for c in REAL_DB.proms[mfg] if name in c["part_number"])
    wire = REAL_DB.convert_to_programmer(REAL_DB.map_chip_record(row, mfg))
    assert wire["algorithm"] == 0x06
    assert not wire["flags"] & FLAG_UNLOCK_555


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
        (_entry(datasheet="datasheets/absent.pdf"), "exists"),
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
