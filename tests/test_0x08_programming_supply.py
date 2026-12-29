"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

The programming supply of the 32-pin 0x08 rows whose datasheets are in
datasheets/Memory_Datasheets/47/.

Each case is a datasheet value, not a value read from the generator: the
generated row must carry the program VPP of its datasheet (the nominal value;
the lowest VPP for a row that also holds a name without a datasheet), and the
program VCC where the row overrides it. The override entry that holds the
values must cite that datasheet, and the
VPP acceptance window that the firmware applies around the row must contain
the whole datasheet program-VPP range.
"""

import json
from pathlib import Path

import pytest

from firestarter.api.voltage import rail_target
from firestarter.database import EpromDatabase

_APP_ROOT = Path(__file__).parent.parent
_DB_FILE = _APP_ROOT / "firestarter" / "data" / "chip_database.json"
_OVERRIDES_FILE = _APP_ROOT / "tools" / "datasheet_overrides.json"
_SHEETS = "datasheets/Memory_Datasheets/47/"

# (override key, part_number field, datasheet, VPP min, row VPP, VPP max,
#  overridden program VCC or None when the row keeps the decoded value)
_ROWS = [
    ("AMIC/A27020", "A27020", "A27020", 12000, 12250, 12500, None),
    ("CYPRESS/CY27H010", "CY27C010,CY27H010", "CY27H010", 12500, 12500, 13000, None),
    ("EON/EN27C010", "EN27C010", "EN27C010", 12500, 12750, 13000, None),
    ("HOLTEK/HT27C010", "HT27C010", "HT27C010", 12300, 12500, 12700, None),
    ("HOLTEK/HT27C020", "HT27C020", "HT27C020", 12300, 12500, 12700, None),
    ("HOLTEK/HT27C040", "HT27C040", "HT27C040", 12300, 12500, 12700, None),
    ("OKI/MSM27C201", "MSM27C201", "MSM27C201", 11250, 11500, 11750, None),
    ("OKI/MSM27C401", "MSM27C401", "MSM27C401", 11250, 11500, 11750, None),
    ("WSI/WS27C010L", "WS27C010L", "WS27C010L", 12500, 12750, 13000, 6250),
]
_IDS = [row[0] for row in _ROWS]


@pytest.fixture(scope="module")
def chip_rows() -> dict:
    data = json.loads(_DB_FILE.read_text(encoding="utf-8"))
    return {
        f"{manufacturer}/{chip['part_number']}": chip
        for manufacturer, chips in data.items()
        for chip in chips
    }


@pytest.fixture(scope="module")
def overrides() -> dict:
    return json.loads(_OVERRIDES_FILE.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("key", "part_number", "sheet", "vpp_min", "vpp", "vpp_max", "vdd"),
    _ROWS,
    ids=_IDS,
)
def test_row_carries_the_datasheet_program_supply(
    chip_rows, key, part_number, sheet, vpp_min, vpp, vpp_max, vdd
):
    manufacturer = key.split("/")[0]
    electrical = chip_rows[f"{manufacturer}/{part_number}"]["electrical"]
    assert electrical["vpp_mv"] == vpp, electrical
    if vdd is not None:
        assert electrical["vdd_mv"] == vdd, electrical


@pytest.mark.parametrize(
    ("key", "part_number", "sheet", "vpp_min", "vpp", "vpp_max", "vdd"),
    _ROWS,
    ids=_IDS,
)
def test_override_entry_cites_the_datasheet(
    overrides, key, part_number, sheet, vpp_min, vpp, vpp_max, vdd
):
    entry = overrides[key]
    assert entry["datasheet"] == f"{_SHEETS}{sheet}.pdf"
    assert (_APP_ROOT / entry["datasheet"]).is_file()
    assert entry["fields"]["electrical.vpp_mv"]["is"] == vpp
    if vdd is None:
        assert "electrical.vdd_mv" not in entry["fields"]
    else:
        assert entry["fields"]["electrical.vdd_mv"]["is"] == vdd


@pytest.mark.parametrize(
    ("key", "part_number", "sheet", "vpp_min", "vpp", "vpp_max", "vdd"),
    _ROWS,
    ids=_IDS,
)
def test_vpp_window_contains_the_datasheet_range(
    key, part_number, sheet, vpp_min, vpp, vpp_max, vdd
):
    name = part_number.split(",")[0]
    target = rail_target(name, db=EpromDatabase())
    assert target is not None
    assert target.rail == "VPP"
    assert target.target_mv == vpp
    assert target.low_mv <= vpp_min, target
    assert vpp_max <= target.high_mv, target
