"""
Tests for the no-DIP name list of tools/build_db.py: `load_no_dip_names`,
`drop_no_dip_names`, the dead-key check, and the shipped file and database.

`tools/` is outside ruff, mypy and coverage. A correct no_dip_names.json never
reaches the refusals of the loader, so a green `python tools/build_db.py` run
does not test them: this module is their only coverage.
"""

import json
from pathlib import Path

import pytest

from tools import build_db

_APP_ROOT = Path(__file__).resolve().parent.parent
_SHIPPED = _APP_ROOT / "tools" / "no_dip_names.json"
_DB_FILE = _APP_ROOT / "firestarter" / "data" / "chip_database.json"


def _write(tmp_path, data):
    path = tmp_path / "no_dip_names.json"
    path.write_text(json.dumps(data))
    return str(path)


class TestLoader:
    def test_absent_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            build_db.load_no_dip_names(str(tmp_path / "none.json"))

    def test_valid_file_loads(self, tmp_path):
        data = {
            "A": [{"part_number": "X1"}, {"part_number": "X2"}],
            "B": [{"part_number": "X2"}],
        }
        assert set(build_db.load_no_dip_names(_write(tmp_path, data))) == {
            ("A", "X1"),
            ("A", "X2"),
            ("B", "X2"),
        }

    @pytest.mark.parametrize(
        "data",
        [
            ["A/X1"],
            {"B": [{"part_number": "X2"}], "A": [{"part_number": "X1"}]},
            {"A": [{"part_number": "X2"}, {"part_number": "X1"}]},
            {"A": []},
            {"A": [{"part_number": ""}]},
            {"A": [{"part_number": "X1,X2"}]},
            {"A": [{"part_number": "X1", "note": "PLCC only"}]},
            {"A": [{"part_number": "X1", "electrical": {"vpp_mv": 1}}]},
            {"A": ["X1"]},
        ],
        ids=[
            "not-object",
            "unsorted-manufacturers",
            "unsorted-names",
            "no-rows",
            "empty-name",
            "two-names",
            "extra-key",
            "a-field",
            "row-not-object",
        ],
    )
    def test_malformed_file_raises(self, tmp_path, data):
        with pytest.raises(ValueError):
            build_db.load_no_dip_names(_write(tmp_path, data))


class TestDrop:
    ENTRIES = {
        ("TI", "TMS28F010B"): {"part_number": "TMS28F010B"},
        ("TI", "TMS28F020"): {"part_number": "TMS28F020"},
    }

    def test_drops_only_the_listed_name_and_keeps_order(self):
        consumed = set()
        kept = build_db.drop_no_dip_names(
            self.ENTRIES, "TI", ["TMS28F010", "TMS28F010A", "TMS28F010B"], consumed
        )
        assert kept == ["TMS28F010", "TMS28F010A"]
        assert consumed == {("TI", "TMS28F010B")}

    def test_same_name_of_another_manufacturer_is_kept(self):
        consumed = set()
        kept = build_db.drop_no_dip_names(
            self.ENTRIES, "OTHER", ["TMS28F020"], consumed
        )
        assert kept == ["TMS28F020"]
        assert consumed == set()

    def test_all_names_dropped_gives_empty_list(self):
        consumed = set()
        assert (
            build_db.drop_no_dip_names(self.ENTRIES, "TI", ["TMS28F020"], consumed)
            == []
        )
        assert consumed == {("TI", "TMS28F020")}

    def test_dead_key_raises(self):
        consumed = set()
        build_db.drop_no_dip_names(self.ENTRIES, "TI", ["TMS28F020"], consumed)
        with pytest.raises(ValueError, match="TMS28F010B"):
            build_db.check_all_rows_used(self.ENTRIES, consumed, "no_dip_names.json")

    def test_all_keys_consumed_does_not_raise(self):
        consumed = set(self.ENTRIES)
        build_db.check_all_rows_used(self.ENTRIES, consumed, "no_dip_names.json")


def test_no_name_of_the_shipped_file_is_in_the_database():
    entries = build_db.load_no_dip_names(str(_SHIPPED))
    assert entries
    rows = json.loads(_DB_FILE.read_text())
    names = {
        (mfg, name.strip())
        for mfg, chips in rows.items()
        for chip in chips
        for name in chip["part_number"].split(",")
    }
    assert names.isdisjoint(entries)
