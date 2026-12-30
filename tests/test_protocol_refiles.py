"""
Tests for tools/protocol_refiles.json and its loader in tools/build_db.py: an
entry files an upstream record under the protocol of the command set that the
part's datasheet gives.

`tools/` is outside ruff, mypy and coverage. The `from tools import build_db`
import puts the loader's refusals under CI.
"""

import json

import pytest

from tools import build_db

from .plan_corpus import REAL_DB

_GOOD_ENTRY = {
    "datasheet": "datasheets/x.pdf",
    "note": "The datasheet gives the 28F010 command set.",
    "page": 3,
    "protocol_id": {"was": 0x08, "is": 0x10},
}


def _write(tmp_path, data):
    path = tmp_path / "protocol_refiles.json"
    path.write_text(json.dumps(data))
    return str(path)


def _entry(**changes):
    return {**_GOOD_ENTRY, **changes}


def test_well_formed_file_loads(tmp_path):
    path = _write(tmp_path, {"A/B": _entry(), "A/C": _entry()})
    assert set(build_db.load_protocol_refiles(path)) == {"A/B", "A/C"}


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        build_db.load_protocol_refiles(str(tmp_path / "absent.json"))


def test_unsorted_keys_raise(tmp_path):
    path = _write(tmp_path, {"A/C": _entry(), "A/B": _entry()})
    with pytest.raises(ValueError, match="ascending order"):
        build_db.load_protocol_refiles(path)


@pytest.mark.parametrize(
    "key,entry,match",
    [
        ("AB", _entry(), "MANUFACTURER/NAME"),
        ("A/", _entry(), "MANUFACTURER/NAME"),
        ("A/B", {"datasheet": "datasheets/x.pdf", "page": 3}, "exactly the keys"),
        ("A/B", _entry(datasheet="/datasheets/x.pdf"), "datasheets/<file>.pdf"),
        ("A/B", _entry(datasheet="UNSOURCED"), "datasheets/<file>.pdf"),
        ("A/B", _entry(page=0), "positive integer"),
        ("A/B", _entry(page="3"), "positive integer"),
        ("A/B", _entry(note=" "), "is empty"),
        ("A/B", _entry(protocol_id={"was": 8}), "pair of integers"),
        ("A/B", _entry(protocol_id={"was": "8", "is": 16}), "pair of integers"),
        ("A/B", _entry(protocol_id={"was": 8, "is": 0x34}), "not a known protocol"),
        ("A/B", _entry(protocol_id={"was": 16, "is": 16}), "no-op"),
    ],
)
def test_malformed_entry_raises(tmp_path, key, entry, match):
    path = _write(tmp_path, {key: entry})
    with pytest.raises(ValueError, match=match):
        build_db.load_protocol_refiles(path)


def test_matching_entry_gives_the_new_protocol_and_is_consumed():
    consumed: set[str] = set()
    proto_id = build_db.apply_protocol_refile(
        {"A/B": _GOOD_ENTRY}, "A", ["B2", "B"], 0x08, consumed
    )
    assert proto_id == 0x10
    assert consumed == {"A/B"}


def test_record_without_entry_keeps_its_protocol():
    consumed: set[str] = set()
    proto_id = build_db.apply_protocol_refile(
        {"A/B": _GOOD_ENTRY}, "OTHER", ["B"], 0x08, consumed
    )
    assert proto_id == 0x08
    assert consumed == set()


def test_stale_was_raises():
    with pytest.raises(ValueError, match="stale re-file entry"):
        build_db.apply_protocol_refile({"A/B": _GOOD_ENTRY}, "A", ["B"], 0x07, set())


def test_two_entries_on_one_record_raise():
    with pytest.raises(ValueError, match="two re-file entries"):
        build_db.apply_protocol_refile(
            {"A/B": _GOOD_ENTRY, "A/C": _GOOD_ENTRY}, "A", ["B", "C"], 0x08, set()
        )


def test_unmatched_entry_raises():
    with pytest.raises(ValueError, match="dead re-file entry"):
        build_db.check_all_protocol_refile_keys_consumed({"A/B": _GOOD_ENTRY}, set())


def test_the_shipped_entries_have_the_new_protocol_in_the_database():
    refiles = build_db.load_protocol_refiles(build_db.PROTOCOL_REFILES_FILE)
    assert refiles
    for key, entry in refiles.items():
        mfg, name = key.split("/")
        rows = [
            chip
            for chip in REAL_DB.proms.get(mfg, [])
            if name in (a.strip() for a in chip["part_number"].split(","))
        ]
        assert rows, key
        for chip in rows:
            assert chip["programming"]["algorithm"] == entry["protocol_id"]["is"], key


def test_the_mx26c2000_row_is_a_28f010_row():
    rows = [
        chip
        for chip in REAL_DB.proms["MACRONIX(MXIC)"]
        if chip["part_number"] == "MX26C2000"
    ]
    assert len(rows) == 1
    chip = rows[0]
    assert chip["pinout"] == "DIP32_28F020"
    assert chip["electrical"]["type"] == "Flash/EEPROM"
    assert chip["electrical"]["vpp_mv"] == 12750
    assert chip["programming"]["algorithm"] == 0x10
    assert chip["programming"]["pulse_duration_us"] == 0
    assert chip["programming"]["chip_id_value"] == "0x0000c2c3"
