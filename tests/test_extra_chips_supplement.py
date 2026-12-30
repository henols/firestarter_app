"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

The chips that infoic.xml does not have: tools/extra_chips.json.

build_db.py merges each record into chip_database.json after the decode loop.
The merge copies the facts unchanged and leaves out the source marker and the
datasheet citation. A record with a VPP needs a pin map with a VPP pin, so that
the voltage is never on an address or /WE pin.
"""

import json
from pathlib import Path

from tools import build_db

_APP_ROOT = Path(__file__).resolve().parent.parent
_SUPPLEMENT_SOURCE = "non-upstream-supplement"


def _load(path: str) -> dict:
    return json.loads((_APP_ROOT / path).read_text(encoding="utf-8"))


def _records() -> list[tuple[str, dict]]:
    extra = _load("tools/extra_chips.json")
    records = [(m, c) for m, cs in extra.items() if isinstance(cs, list) for c in cs]
    assert records
    return records


def test_every_supplement_record_cites_a_datasheet() -> None:
    for mfg, record in _records():
        name = f"{mfg}/{record['part_number']}"
        assert record.get("source") == _SUPPLEMENT_SOURCE, name
        assert record.get("datasheet"), name


def test_the_merge_copies_only_the_facts() -> None:
    db = _load("firestarter/data/chip_database.json")
    for mfg, record in _records():
        facts = {k: v for k, v in record.items() if k in build_db.FACT_KEYS}
        assert facts in db[mfg], f"{mfg}/{record['part_number']}"


def test_a_supplement_record_with_vpp_has_a_vpp_pin() -> None:
    pinouts = _load("firestarter/data/pinouts.json")
    for mfg, record in _records():
        if record["electrical"].get("vpp_mv"):
            pins = pinouts[record["pinout"]]["pins"]
            assert pins.get("vpp-pin"), f"{mfg}/{record['part_number']}"
