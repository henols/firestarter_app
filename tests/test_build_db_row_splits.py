"""
Tests for the row splits of tools/build_db.py: `load_row_splits`,
`split_row_names`, the dead-key check, and the shipped file and database.

`tools/` is outside ruff, mypy and coverage. A correct row_splits.json never
reaches the refusals of the loader, so a green `python tools/build_db.py` run
does not test them: this module is their only coverage.
"""

import json
from pathlib import Path

import pytest

from firestarter.database import EpromDatabase
from firestarter.eprom_info import resolve_chip
from tools import build_db

_APP_ROOT = Path(__file__).resolve().parent.parent
_SHIPPED = _APP_ROOT / "tools" / "row_splits.json"
_DB_FILE = _APP_ROOT / "firestarter" / "data" / "chip_database.json"
_SHEET = "datasheets/Memory_Datasheets/47/AT27BV010.pdf"
_SPLIT = {
    "AT27BV010",
    "AT27BV020",
    "AT27BV040",
    "AT27LV010A",
    "AT27LV020A",
    "AT27LV040A",
}
_REMAINDER = ("AT27LV010", "AT27LV020", "AT27LV040")


def _entry(**changes):
    entry = {"datasheet": _SHEET, "note": "p.7: VPP = 13.0 +/- 0.25V."}
    entry.update(changes)
    return entry


def _write(tmp_path, data):
    path = tmp_path / "tools" / "row_splits.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    sheet = tmp_path / _SHEET
    sheet.parent.mkdir(parents=True, exist_ok=True)
    sheet.write_bytes(b"%PDF")
    path.write_text(json.dumps(data))
    return str(path)


class TestLoad:
    def test_missing_file_gives_no_entries(self, tmp_path):
        assert build_db.load_row_splits(str(tmp_path / "none.json")) == {}

    def test_valid_file_loads(self, tmp_path):
        data = {"A/X1": _entry(), "B/X2": _entry()}
        assert build_db.load_row_splits(_write(tmp_path, data)) == data

    @pytest.mark.parametrize(
        "data",
        [
            [],
            {"B/X2": _entry(), "A/X1": _entry()},
            {"X1": _entry()},
            {"A/B/X1": _entry()},
            {"A/": _entry()},
            {"A/X1": _entry(datasheet="UNSOURCED")},
            {"A/X1": _entry(datasheet="datasheets/none.pdf")},
            {"A/X1": _entry(datasheet="/" + _SHEET)},
            {"A/X1": _entry(note="")},
            {"A/X1": _entry(extra=1)},
            {"A/X1": {"datasheet": _SHEET}},
            {"A/X1": "13.0 V"},
        ],
        ids=[
            "not-object",
            "unsorted",
            "no-manufacturer",
            "two-slashes",
            "empty-name",
            "unsourced",
            "missing-sheet",
            "absolute-sheet",
            "empty-note",
            "extra-key",
            "no-note",
            "entry-not-object",
        ],
    )
    def test_malformed_file_raises(self, tmp_path, data):
        with pytest.raises(ValueError):
            build_db.load_row_splits(_write(tmp_path, data))


class TestSplit:
    ENTRIES = {"ATMEL/AT27BV010": _entry(), "ATMEL/AT27LV010A": _entry()}

    def test_row_without_entry_is_one_row(self):
        consumed = set()
        rows = build_db.split_row_names(
            self.ENTRIES, "ATMEL", ["AT27C010", "AT27C010L"], consumed
        )
        assert rows == [["AT27C010", "AT27C010L"]]
        assert consumed == set()

    def test_listed_names_follow_the_remainder_in_infoic_order(self):
        consumed = set()
        rows = build_db.split_row_names(
            self.ENTRIES, "ATMEL", ["AT27BV010", "AT27LV010", "AT27LV010A"], consumed
        )
        assert rows == [["AT27LV010"], ["AT27BV010"], ["AT27LV010A"]]
        assert consumed == set(self.ENTRIES)

    def test_same_name_of_another_manufacturer_is_not_split(self):
        consumed = set()
        rows = build_db.split_row_names(
            self.ENTRIES, "OTHER", ["AT27BV010", "AT27LV010"], consumed
        )
        assert rows == [["AT27BV010", "AT27LV010"]]
        assert consumed == set()

    def test_split_of_the_only_name_raises(self):
        with pytest.raises(ValueError, match="AT27BV010"):
            build_db.split_row_names(self.ENTRIES, "ATMEL", ["AT27BV010"], set())

    def test_split_of_every_name_raises(self):
        with pytest.raises(ValueError, match="no name"):
            build_db.split_row_names(
                self.ENTRIES, "ATMEL", ["AT27BV010", "AT27LV010A"], set()
            )

    def test_dead_key_raises(self):
        consumed = set()
        build_db.split_row_names(
            self.ENTRIES, "ATMEL", ["AT27BV010", "AT27LV010"], consumed
        )
        with pytest.raises(ValueError, match="AT27LV010A"):
            build_db.check_all_override_keys_consumed(self.ENTRIES, consumed)


class TestShipped:
    def test_shipped_file_loads_and_names_the_split_parts(self):
        entries = build_db.load_row_splits(str(_SHIPPED))
        assert {key.split("/")[1] for key in entries} == _SPLIT
        for key, entry in entries.items():
            assert entry["datasheet"].endswith(f"/{key.split('/')[1]}.pdf")

    def test_each_split_name_has_a_row_of_its_own(self):
        rows = json.loads(_DB_FILE.read_text())
        part_numbers = {chip["part_number"] for chip in rows["ATMEL"]}
        assert _SPLIT | set(_REMAINDER) <= part_numbers

    @pytest.mark.parametrize("name", sorted(_SPLIT))
    def test_split_name_programs_at_its_datasheet_vpp(self, name):
        config, _ = EpromDatabase(skip_local_override=True).get_eprom_config(name)
        electrical = config["electrical"]
        assert config["part_number"] == name
        assert electrical["vpp_mv"] == 13000
        assert electrical["vdd_mv"] == 6500
        assert electrical["vcc_mv"] == 5000

    @pytest.mark.parametrize("name", _REMAINDER)
    def test_remainder_name_keeps_the_decoded_vpp(self, name):
        config, _ = EpromDatabase(skip_local_override=True).get_eprom_config(name)
        electrical = config["electrical"]
        assert config["part_number"] == name
        assert electrical["vpp_mv"] == 12000
        assert electrical["vdd_mv"] == 5500

    @pytest.mark.parametrize("name", sorted(_SPLIT) + list(_REMAINDER))
    def test_every_name_resolves_without_force(self, name):
        resolve_chip(name, db=EpromDatabase(skip_local_override=True))
