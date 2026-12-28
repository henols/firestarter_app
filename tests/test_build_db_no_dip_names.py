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

from firestarter.database import EpromDatabase
from tools import build_db

_APP_ROOT = Path(__file__).resolve().parent.parent
_SHIPPED = _APP_ROOT / "tools" / "no_dip_names.json"
_DB_FILE = _APP_ROOT / "firestarter" / "data" / "chip_database.json"
_SHEET = "datasheets/Memory_Datasheets/48/TMS28F020.pdf"
_DROPPED = {
    "TMS28F010B",
    "TMS28F020",
    "M28F201",
    "M5M28F101A",
    "AT27BV010",
    "AT27BV020",
    "AT27BV040",
    "AT27LV010A",
    "AT27LV020A",
    "AT27LV040A",
}
_KEPT = (
    ("TMS28F010", "DIP32_28F020"),
    ("TMS28F010A", "DIP32_28F020"),
    ("M5M28F101", "DIP32_28F020"),
    ("AT27LV010", "DIP32_27C020"),
    ("AT27LV020", "DIP32_27C020"),
    ("AT27LV040", "DIP32_STD"),
)


def _entry(**changes):
    entry = {"datasheet": _SHEET, "note": "p.1: PLCC and TSOP only."}
    entry.update(changes)
    return entry


def _write(tmp_path, data):
    tools_dir = tmp_path / "tools"
    tools_dir.mkdir(exist_ok=True)
    sheet = tmp_path / _SHEET
    sheet.parent.mkdir(parents=True, exist_ok=True)
    sheet.write_bytes(b"%PDF")
    path = tools_dir / "no_dip_names.json"
    path.write_text(json.dumps(data))
    return str(path)


class TestLoader:
    def test_absent_file_returns_empty_mapping(self, tmp_path):
        assert build_db.load_no_dip_names(str(tmp_path / "none.json")) == {}

    def test_valid_file_loads(self, tmp_path):
        data = {"A/X1": _entry(), "B/X2": _entry()}
        assert build_db.load_no_dip_names(_write(tmp_path, data)) == data

    @pytest.mark.parametrize(
        "data",
        [
            ["A/X1"],
            {"B/X2": _entry(), "A/X1": _entry()},
            {"X1": _entry()},
            {"A/B/X1": _entry()},
            {"A/": _entry()},
            {"A/X1": _entry(datasheet="UNSOURCED")},
            {"A/X1": _entry(datasheet="datasheets/none.pdf")},
            {"A/X1": _entry(datasheet="/" + _SHEET)},
            {"A/X1": _entry(datasheet="datasheets")},
            {"A/X1": _entry(note="")},
            {"A/X1": _entry(note="  ")},
            {"A/X1": _entry(extra=1)},
            {"A/X1": {"datasheet": _SHEET}},
            {"A/X1": "PLCC"},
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
            "sheet-is-directory",
            "empty-note",
            "blank-note",
            "extra-key",
            "no-note",
            "entry-not-object",
        ],
    )
    def test_malformed_file_raises(self, tmp_path, data):
        with pytest.raises(ValueError):
            build_db.load_no_dip_names(_write(tmp_path, data))


class TestDrop:
    ENTRIES = {"TI/TMS28F010B": _entry(), "TI/TMS28F020": _entry()}

    def test_drops_only_the_listed_name_and_keeps_order(self):
        consumed = set()
        kept = build_db.drop_no_dip_names(
            self.ENTRIES, "TI", ["TMS28F010", "TMS28F010A", "TMS28F010B"], consumed
        )
        assert kept == ["TMS28F010", "TMS28F010A"]
        assert consumed == {"TI/TMS28F010B"}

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
        assert consumed == {"TI/TMS28F020"}

    def test_dead_key_raises(self):
        consumed = set()
        build_db.drop_no_dip_names(self.ENTRIES, "TI", ["TMS28F020"], consumed)
        with pytest.raises(ValueError, match="TMS28F010B"):
            build_db.check_all_override_keys_consumed(self.ENTRIES, consumed)

    def test_all_keys_consumed_does_not_raise(self):
        consumed = set(self.ENTRIES)
        build_db.check_all_override_keys_consumed(self.ENTRIES, consumed)


class TestShipped:
    def test_shipped_file_loads_and_names_the_dropped_parts(self):
        entries = build_db.load_no_dip_names(str(_SHIPPED))
        assert {key.split("/")[1] for key in entries} == _DROPPED
        for entry in entries.values():
            assert (_APP_ROOT / entry["datasheet"]).is_file()

    def test_database_has_no_dropped_name(self):
        rows = json.loads(_DB_FILE.read_text())
        names = {
            name.strip()
            for chips in rows.values()
            for chip in chips
            for name in chip["part_number"].split(",")
        }
        assert names.isdisjoint(_DROPPED)

    @pytest.mark.parametrize(("name", "pinout"), _KEPT)
    def test_names_without_entry_still_resolve_on_dip(self, name, pinout):
        db = EpromDatabase(skip_local_override=True)
        config, _ = db.get_eprom_config(name)
        assert config["pinout"] == pinout
