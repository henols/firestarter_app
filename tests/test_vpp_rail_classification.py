"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

The VPP path of each row with a VPP of 18 V or more.

`_ALGORITHM_TO_VPP_PATH` is a copy of the VPP path of the firmware parameter
table: the host has no access to that table. A change of the path in the
firmware does not fail these tests.
"""

import json
from pathlib import Path

_FA_DIR = Path(__file__).parent.parent
_DB_FILE = _FA_DIR / "firestarter" / "data" / "chip_database.json"

_VPP_CENSUS_FLOOR_MV = 18000

_ALGORITHM_TO_VPP_PATH = {
    0x07: "drop-resistor",
    0x08: "drop-resistor",
    0x0B: "direct-vpe",
}


def _load_db() -> dict:
    return json.loads(_DB_FILE.read_text(encoding="utf-8"))


def _all_chips(db: dict):
    for mfg, chips in db.items():
        for chip in chips:
            yield mfg, chip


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
