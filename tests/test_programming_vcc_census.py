"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

The predicate for a programming VCC above the rail of the shield.

Each row that `programming_vcc_over_rail_mv` selects is a UV-EPROM, and no row
at the 5500 mV operating VCC is among them. The predicate is strictly above the
rail. It returns None for a record without a usable `electrical.vdd_mv`, which
only a `~/.firestarter/database.json` override can have.
"""

import json
from pathlib import Path

from firestarter.eprom_info import _SHIELD_FIXED_VCC_MV, programming_vcc_over_rail_mv

_FA_DIR = Path(__file__).parent.parent
_DB_FILE = _FA_DIR / "firestarter" / "data" / "chip_database.json"


def _load_db() -> dict:
    return json.loads(_DB_FILE.read_text(encoding="utf-8"))


def _all_chips(db: dict):
    for mfg, chips in db.items():
        for chip in chips:
            yield mfg, chip


def test_predicate_fails_open_on_absent_null_zero_and_non_integer_vdd() -> None:
    """The live shipped database has zero rows in any of
    these states, because `build_db.py` decodes `vdd_mv` through a
    `.get(..., 5000)` default. The branch is nonetheless live in production
    because `EpromDatabase` merges `~/.firestarter/database.json` over the
    packaged database -- so it is neither dead code nor a hypothetical.
    """
    assert programming_vcc_over_rail_mv({"electrical": {}}) is None
    assert programming_vcc_over_rail_mv({"electrical": {"vdd_mv": None}}) is None
    assert programming_vcc_over_rail_mv({"electrical": {"vdd_mv": 0}}) is None
    assert (
        programming_vcc_over_rail_mv({"electrical": {"vdd_mv": "not-a-number"}}) is None
    )
    assert programming_vcc_over_rail_mv({}) is None
    assert programming_vcc_over_rail_mv(None) is None


def test_predicate_fails_open_on_a_non_dict_electrical() -> None:
    """A merged local override can carry any JSON type for `electrical`."""
    for bad in ("5V", 5000, ["vdd_mv", 9000]):
        assert programming_vcc_over_rail_mv({"electrical": bad}) is None


def _elevated(db: dict) -> list:
    return [
        (mfg, chip)
        for mfg, chip in _all_chips(db)
        if programming_vcc_over_rail_mv(chip) is not None
    ]


def test_every_elevated_row_is_a_uv_eprom() -> None:
    rows = _elevated(_load_db())
    assert rows
    offenders = [
        f"{mfg}/{chip['part_number']}"
        for mfg, chip in rows
        if chip["electrical"]["type"] != "UV-EPROM"
    ]
    assert not offenders, offenders


def test_no_5500_mv_row_is_elevated() -> None:
    offenders = [
        f"{mfg}/{chip['part_number']}"
        for mfg, chip in _elevated(_load_db())
        if chip["electrical"]["vcc_mv"] == 5500
    ]
    assert not offenders, offenders


def test_predicate_is_strictly_above_the_rail_not_at_or_above() -> None:
    at_rail = {"electrical": {"vdd_mv": _SHIELD_FIXED_VCC_MV}}
    above_rail = {"electrical": {"vdd_mv": _SHIELD_FIXED_VCC_MV + 1}}
    assert programming_vcc_over_rail_mv(at_rail) is None
    assert programming_vcc_over_rail_mv(above_rail) is not None
