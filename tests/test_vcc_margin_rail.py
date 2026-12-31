"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Tests for the VCC margin-rail substitution in `tools/build_db.py`.

`infoic.xml`'s VCC nibble `2` decodes FAITHFULLY to 4000 mV
(`VCC_VOLTAGES[0x02]`, [VERIFIED: upstream database.c#L182-L190 @
a8efaedc -- xg_vcc_voltages[]]). But 4000 mV is the TL866's low-margin VCC
*verify* rail, not any part's operating supply. `build_db.py`'s
post-construction margin-rail substitution (`_VCC_MARGIN_RAIL_MV`) substitutes
the chip's own already-decoded `vdd_mv` wherever `vcc_mv` lands on the rail --
keyed on the DECODED VALUE alone, never a part number, type, or algorithm.

Coverage:
  1. Zero-at-rail: no chip in the generated database has
     `electrical.vcc_mv == 4000`.
  2. `VCC_VOLTAGES[0x02]` decodes to 4000 -- the decode table
     itself is never edited, only the value read from it afterward; and
     the generator carries no `_PAGE_SIZE_BY_PART` attribute at all -- no
     part-number-keyed page-size table exists, curated or otherwise.
"""

import json
from pathlib import Path

_FA_DIR = Path(__file__).parent.parent
_DB_FILE = _FA_DIR / "firestarter" / "data" / "chip_database.json"

# The 4000 mV VCC margin rail (VCC_VOLTAGES[0x02]).
_VCC_MARGIN_RAIL_MV = 4000


def _load_db(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _collect_margin_rail_offenders(db: dict) -> list[str]:
    """Every chip whose electrical.vcc_mv is still the 4000 mV margin rail.
    Empty means the substitution ran to completion."""
    return [
        f"{mfr}/{chip.get('part_number', '?')}"
        for mfr, chips in db.items()
        for chip in chips
        if chip["electrical"]["vcc_mv"] == _VCC_MARGIN_RAIL_MV
    ]


def test_zero_chips_at_margin_rail():
    """No chip_database.json entry has electrical.vcc_mv == 4000.

    A non-empty offender list means the margin-rail substitution
    (build_db.py's post-construction mutation) failed to run, or ran
    incompletely, on at least one chip.
    """
    offenders = _collect_margin_rail_offenders(_load_db(_DB_FILE))
    assert not offenders, (
        "Expected zero chips at the 4000 mV VCC margin rail; "
        f"found {len(offenders)}: {offenders}"
    )


def test_vcc_voltages_table_unedited_and_no_new_part_keyed_dict():
    """VCC_VOLTAGES[0x02] still decodes to 4000 -- the margin-rail
    substitution sits AFTER the decode table, never inside it. And
    the generator carries no _PAGE_SIZE_BY_PART attribute at all -- the
    page size is generated from upstream provenance, never curated."""
    from tools import build_db

    assert build_db.VCC_VOLTAGES[0x02] == 4000, (
        "VCC_VOLTAGES[0x02] must still decode to 4000 -- the decode table "
        "itself must never be edited by the margin-rail substitution"
    )
    assert build_db._VCC_MARGIN_RAIL_MV == 4000, (
        "_VCC_MARGIN_RAIL_MV must be single-sourced from VCC_VOLTAGES[0x02]"
    )
    assert not hasattr(build_db, "_PAGE_SIZE_BY_PART"), (
        "build_db must carry no part-number-keyed page-size table -- the "
        "page size is generated from upstream provenance, never curated"
    )
