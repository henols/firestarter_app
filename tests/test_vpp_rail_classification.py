"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

The VPP path of each row with a VPP of 18 V or more.

`_ALGORITHM_TO_VPP_PATH` is a copy of the VPP path of the firmware parameter
table: the host has no access to that table. A change of the path in the
firmware does not fail these tests.

A row on the drop-resistor path above 18 V must cite a datasheet, in
tools/datasheet_overrides.json or in tools/extra_chips.json.
"""

import json
from pathlib import Path

_FA_DIR = Path(__file__).parent.parent
_DB_FILE = _FA_DIR / "firestarter" / "data" / "chip_database.json"
_OVERRIDES_FILE = _FA_DIR / "tools" / "datasheet_overrides.json"

_VPP_CENSUS_FLOOR_MV = 18000

_ALGORITHM_TO_VPP_PATH = {
    0x07: "drop-resistor",
    0x08: "drop-resistor",
    0x0B: "direct-vpe",
}


_SUPPLEMENT_SOURCE = "non-upstream-supplement"


def _load_db() -> dict:
    return json.loads(_DB_FILE.read_text(encoding="utf-8"))


def _load_overrides() -> dict:
    return json.loads(_OVERRIDES_FILE.read_text(encoding="utf-8"))


def _all_chips(db: dict):
    for mfg, chips in db.items():
        for chip in chips:
            yield mfg, chip


def _rows_on_path(rows, path: str) -> list:
    return [
        (mfg, chip)
        for mfg, chip in rows
        if _ALGORITHM_TO_VPP_PATH.get(chip["programming"]["algorithm"]) == path
    ]


def _cited_supplement_part_numbers() -> set[str]:
    """Part numbers of the tools/extra_chips.json rows that carry the
    non-upstream source marker and a datasheet citation. The generated DB
    holds facts only, so the citation is read from the source file."""
    extra = json.loads(
        (_FA_DIR / "tools" / "extra_chips.json").read_text(encoding="utf-8")
    )
    return {
        record["part_number"]
        for records in extra.values()
        if isinstance(records, list)
        for record in records
        if record.get("source") == _SUPPLEMENT_SOURCE
        and record.get("datasheet") not in (None, "", "UNSOURCED")
    }


def _is_cited_supplement_row(chip: dict) -> bool:
    return chip["part_number"] in _cited_supplement_part_numbers()


def _high_vpp_rows(db: dict) -> list:
    return [
        (mfg, chip)
        for mfg, chip in _all_chips(db)
        if chip["electrical"].get("vpp_mv", 0) >= _VPP_CENSUS_FLOOR_MV
    ]


def test_each_high_vpp_row_has_a_known_path_and_its_pin_count() -> None:
    pin_counts = {"drop-resistor": 28, "direct-vpe": 24}
    rows = _high_vpp_rows(_load_db())
    assert rows
    for mfg, chip in rows:
        name = f"{mfg}/{chip['part_number']}"
        path = _ALGORITHM_TO_VPP_PATH.get(chip["programming"]["algorithm"])
        assert path is not None, name
        assert chip["electrical"]["pin_count"] == pin_counts[path], name


def test_every_drop_resistor_row_above_the_floor_is_datasheet_backed() -> None:
    cited_keys = {
        key
        for key, entry in _load_overrides().items()
        if "electrical.vpp_mv" in entry.get("fields", {})
        and entry.get("datasheet") != "UNSOURCED"
    }
    unbacked = [
        f"{mfg}/{chip['part_number']}"
        for mfg, chip in _rows_on_path(_high_vpp_rows(_load_db()), "drop-resistor")
        if chip["electrical"]["vpp_mv"] > _VPP_CENSUS_FLOOR_MV
        and not _is_cited_supplement_row(chip)
        and not any(
            f"{mfg}/{alias.strip()}" in cited_keys
            for alias in chip["part_number"].split(",")
        )
    ]
    assert not unbacked, unbacked
