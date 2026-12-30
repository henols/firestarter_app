"""
The page size of each row of chip_database.json.

`programming.page_size` is a fact only for the protocols that write pages: 0x05
and 0x0D. Each 0x05 row and each DIP24_2816 row has it. A 0x0D row that the
catalog files under another protocol has none, unless a datasheet override
sets it.
"""

import json
from pathlib import Path

from firestarter.chip_resolver import resolve_chip
from firestarter.database import EpromDatabase
from firestarter.exceptions import ChipNotImplementedError

_DB_FILE = Path(__file__).parent.parent / "firestarter" / "data" / "chip_database.json"
_SHIELD_MIN_VCC_MV = 4500


def _rows() -> list[tuple[str, dict]]:
    db = json.loads(_DB_FILE.read_text(encoding="utf-8"))
    return [
        (f"{mfr}/{chip['part_number']}", chip)
        for mfr, chips in db.items()
        for chip in chips
    ]


def test_every_page_size_is_a_power_of_two_in_range() -> None:
    sizes = {
        name: chip["programming"]["page_size"]
        for name, chip in _rows()
        if "page_size" in chip["programming"]
    }
    assert sizes
    offenders = {n: v for n, v in sizes.items() if not 1 <= v <= 512 or v & (v - 1)}
    assert not offenders, offenders


def test_only_page_write_protocols_have_a_page_size() -> None:
    offenders = [
        name
        for name, chip in _rows()
        if "page_size" in chip["programming"]
        and chip["programming"]["algorithm"] not in (0x05, 0x0D)
    ]
    assert not offenders, offenders


def test_every_0x05_and_dip24_2816_row_has_a_page_size() -> None:
    offenders = [
        name
        for name, chip in _rows()
        if (chip["programming"]["algorithm"] == 0x05 or chip["pinout"] == "DIP24_2816")
        and "page_size" not in chip["programming"]
    ]
    assert not offenders, offenders


def test_every_0x0d_row_has_the_upstream_page_and_protect_fields() -> None:
    offenders = [
        name
        for name, chip in _rows()
        if chip["programming"]["algorithm"] == 0x0D
        and not {"protect_on_after", "infoic_page_size_raw"} <= set(chip["programming"])
    ]
    assert not offenders, offenders


def test_a_0x0d_row_is_refused_without_force_only_for_a_low_vcc() -> None:
    db = EpromDatabase(skip_local_override=True)
    for mfr, chips in db.proms.items():
        for chip in chips:
            if chip["programming"]["algorithm"] != 0x0D:
                continue
            name = db.qualified_chip_name(chip["part_number"].split(",")[0], chip, mfr)
            try:
                resolve_chip(name, db)
                refused = False
            except ChipNotImplementedError:
                refused = True
            assert refused == (chip["electrical"]["vcc_mv"] < _SHIELD_MIN_VCC_MV), name
