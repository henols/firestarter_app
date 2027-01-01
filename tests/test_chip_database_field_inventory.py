"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The fields of chip_database.json.

A new field from the generator or from tools/extra_chips.json fails a test until
it is in one of the lists below, and so does a row without a required field.
"""

import json
from pathlib import Path

import pytest

_DB_FILE = Path(__file__).parent.parent / "firestarter" / "data" / "chip_database.json"

_REQUIRED = {
    "programming": {
        "algorithm",
        "chip_id_check",
        "chip_id_value",
        "pulse_duration_us",
    },
    "electrical": {"pin_count", "size_bytes", "type", "vcc_mv", "vdd_mv"},
}
_OPTIONAL = {
    "programming": {
        "boot_block_lockout",
        "can_erase",
        "fast_algorithm",
        "infoic_page_size_raw",
        "margin_mode",
        "page_size",
        "protect_off_before",
        "protect_on_after",
        "unlock_addresses",
    },
    "electrical": {"non_volatile", "vpp_mv"},
}


@pytest.mark.parametrize("level", ["programming", "electrical"])
def test_every_row_has_the_known_fields(level: str) -> None:
    db = json.loads(_DB_FILE.read_text(encoding="utf-8"))
    rows = [(mfg, chip) for mfg, chips in db.items() for chip in chips]
    assert rows
    for mfg, chip in rows:
        name = f"{mfg}/{chip['part_number']}"
        keys = set(chip[level])
        assert _REQUIRED[level] <= keys, (name, _REQUIRED[level] - keys)
        assert keys <= _REQUIRED[level] | _OPTIONAL[level], (name, keys)
