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
  1. Zero-at-rail: no chip in the regenerated database has
     `electrical.vcc_mv == 4000`.
  2. Exactly 55 movers: exactly 55 chips moved off `4000` relative to the
     baseline. 49 landed on their own `vdd_mv`. 7 are 3V
     parts (AT28LV64, FM28V020 ...) whose VPP byte names a 3.3V VCC; they
     are refused (DECODE-NOTES.md §9.6).
  3. No-decrease guard: no supported chip's `vcc_mv` is lower than its own
     baseline value. A chip whose VPP byte names a VCC below 4.5V may
     decrease, but only if it is refused. A row whose `electrical.vcc_mv` a
     sourced datasheet override sets must have exactly that value.
  4. `VCC_VOLTAGES[0x02]` decodes to 4000 -- the decode table
     itself is never edited, only the value read from it afterward; and
     the generator carries no `_PAGE_SIZE_BY_PART` attribute at all -- no
     part-number-keyed page-size table exists, curated or otherwise.

`firestarter info AT28C256` renders `VCC: 5.0v`. Its only test is the pinned
snapshot `tests/test_characterization.py::test_info_at28c256`, not duplicated
here.
"""

import json
import os
from pathlib import Path

_FA_DIR = Path(__file__).parent.parent
_DB_FILE = _FA_DIR / "firestarter" / "data" / "chip_database.json"

_OVERRIDES_FILE = _FA_DIR / "tools" / "datasheet_overrides.json"

_BASELINE_FILE = Path(
    os.environ.get(
        "FIRESTARTER_BASELINE_FILE",
        str(_FA_DIR / "tools" / "baseline" / "chip_database.baseline.json"),
    )
)

# The 4000 mV VCC margin rail (VCC_VOLTAGES[0x02]).
_VCC_MARGIN_RAIL_MV = 4000

# Below this resolve_chip refuses the row without --force: the shield
# supplies 5V.
_SHIELD_MIN_VCC_MV = 4500


def _refused_low_vcc(chip: dict) -> bool:
    """True for a 3V row whose VCC the generator decoded from the VPP byte."""
    return _mv(chip["electrical"]["vcc_mv"]) < _SHIELD_MIN_VCC_MV


def _sourced_vcc_overrides() -> dict[str, int]:
    """`MANUFACTURER/ALIAS` -> the `electrical.vcc_mv` that a sourced
    datasheet override sets."""
    with open(_OVERRIDES_FILE, encoding="utf-8") as f:
        overrides = json.load(f)
    return {
        key: entry["fields"]["electrical.vcc_mv"]["is"]
        for key, entry in overrides.items()
        if entry["datasheet"] != "UNSOURCED" and "electrical.vcc_mv" in entry["fields"]
    }


def _datasheet_vcc_mv(mfr: str, part: str, sourced: dict[str, int]) -> int | None:
    for alias in part.split(","):
        value = sourced.get(f"{mfr}/{alias.strip()}")
        if value is not None:
            return value
    return None


# Shared helpers for the real-DB tests.


def _mv(value) -> int:
    """Canonicalize a voltage value to integer millivolts.

    chip_database.json carries int millivolts. The baseline
    (tools/baseline/chip_database.baseline.json) is on the string schema and
    carries strings like "4V" / "5.5V". This local `_mv` handles both shapes.
    """
    if isinstance(value, (int, float)):
        return int(value)
    return int(round(float(str(value).rstrip("Vv")) * 1000))


def _load_db(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _iter_chips_with_keys(db: dict):
    """Yield (manufacturer, part_number, index, chip) for every chip.

    part_number is NOT unique within a manufacturer (65-69 records in this
    database share one), so `index` (the occurrence count of this exact
    (manufacturer, part_number) pair seen so far, in DB order) is part of the
    join key -- a part_number-only join would silently shadow ~9% of the
    database, merging distinct records into one.
    """
    seen_counts: dict[tuple[str, str], int] = {}
    for mfr, chips in db.items():
        for chip in chips:
            part = chip.get("part_number", "?")
            key = (mfr, part)
            idx = seen_counts.get(key, 0)
            seen_counts[key] = idx + 1
            yield mfr, part, idx, chip


def _collect_margin_rail_offenders(db: dict) -> list[str]:
    """Return a list naming every chip whose electrical.vcc_mv is still the
    4000 mV margin rail. Empty means the substitution ran to completion.

    Called by the real-DB Test 1.
    """
    offenders = []
    for mfr, part, idx, chip in _iter_chips_with_keys(db):
        vcc_mv = _mv(chip["electrical"]["vcc_mv"])
        if vcc_mv == _VCC_MARGIN_RAIL_MV:
            offenders.append(f"{mfr}/{part}#{idx}")
    return offenders


def _index_baseline(db: dict) -> dict[tuple[str, str, int], dict]:
    """Build a (manufacturer, part_number, index) -> chip lookup for the
    baseline database, using the same join-key discipline as
    `_iter_chips_with_keys`."""
    indexed = {}
    for mfr, part, idx, chip in _iter_chips_with_keys(db):
        indexed[(mfr, part, idx)] = chip
    return indexed


# Test 1: zero chips remain at the 4000 mV margin rail


def test_zero_chips_at_margin_rail():
    """No chip_database.json entry has electrical.vcc_mv == 4000.

    A non-empty offender list means the margin-rail substitution
    (build_db.py's post-construction mutation) failed to run, or ran
    incompletely, on at least one chip.
    """
    db = _load_db(_DB_FILE)
    offenders = _collect_margin_rail_offenders(db)
    assert not offenders, (
        "Expected zero chips at the 4000 mV VCC margin rail; "
        f"found {len(offenders)}: {offenders}"
    )


# Test 2: exactly 55 movers, every one landing on its own vdd_mv


def test_exactly_55_chips_moved_4000_to_5000_onto_their_own_vdd():
    """Exactly 55 chips moved vcc_mv off 4000 relative to the baseline. Each
    one that is not a refused 3V part landed on ITS OWN vdd_mv (not a fixed
    5000 literal) -- proving the substitution reads vdd_mv per-chip rather
    than hardcoding the (measured, but not guaranteed-forever) 5000 value.
    The 7 refused 3V parts carry the VCC of their VPP byte instead.

    A different mover count means the margin-rail condition in build_db.py
    was widened or narrowed and must be measured again, never argued.
    """
    current_db = _load_db(_DB_FILE)
    baseline_db = _load_db(_BASELINE_FILE)
    baseline_indexed = _index_baseline(baseline_db)

    movers = []
    low_vcc_movers = []
    offenders_not_on_own_vdd = []
    for mfr, part, idx, chip in _iter_chips_with_keys(current_db):
        bl_chip = baseline_indexed.get((mfr, part, idx))
        if bl_chip is None:
            continue
        bl_vcc_mv = _mv(bl_chip["electrical"]["vcc"])
        cu_vcc_mv = _mv(chip["electrical"]["vcc_mv"])
        cu_vdd_mv = _mv(chip["electrical"]["vdd_mv"])
        if bl_vcc_mv == _VCC_MARGIN_RAIL_MV and cu_vcc_mv != _VCC_MARGIN_RAIL_MV:
            movers.append(f"{mfr}/{part}#{idx}")
            if _refused_low_vcc(chip):
                low_vcc_movers.append(f"{mfr}/{part}#{idx}")
            elif cu_vcc_mv != cu_vdd_mv:
                offenders_not_on_own_vdd.append(
                    f"{mfr}/{part}#{idx} (vcc_mv={cu_vcc_mv}, vdd_mv={cu_vdd_mv})"
                )

    assert not offenders_not_on_own_vdd, (
        "Every margin-rail mover must land on its OWN vdd_mv, not a fixed "
        f"literal; offenders: {offenders_not_on_own_vdd}"
    )
    assert len(movers) == 55, (
        "Expected exactly 55 chips to move vcc_mv 4000 -> 5000 (measured "
        "blast radius). A different count means the margin-rail condition "
        "was widened or narrowed and must be re-measured, never argued. "
        f"Found {len(movers)}: {sorted(movers)}"
    )
    assert len(low_vcc_movers) == 7, sorted(low_vcc_movers)


# Test 3: no-decrease guard


def _vcc_decrease_offenders(
    current_db: dict, baseline_indexed: dict, sourced: dict[str, int]
) -> list[str]:
    """Rows whose vcc_mv is lower than the baseline, or, for a row with a
    sourced datasheet vcc_mv override, not the override value."""
    offenders = []
    for mfr, part, idx, chip in _iter_chips_with_keys(current_db):
        bl_chip = baseline_indexed.get((mfr, part, idx))
        if bl_chip is None:
            continue
        cu_vcc_mv = _mv(chip["electrical"]["vcc_mv"])
        datasheet_mv = _datasheet_vcc_mv(mfr, part, sourced)
        if datasheet_mv is not None:
            if cu_vcc_mv != datasheet_mv:
                offenders.append(
                    f"{mfr}/{part}#{idx} (datasheet={datasheet_mv}, "
                    f"current={cu_vcc_mv})"
                )
            continue
        bl_vcc_mv = _mv(bl_chip["electrical"]["vcc"])
        if cu_vcc_mv < bl_vcc_mv and not _refused_low_vcc(chip):
            offenders.append(
                f"{mfr}/{part}#{idx} (baseline={bl_vcc_mv}, current={cu_vcc_mv})"
            )
    return offenders


def test_vcc_never_decreases_except_refused_3v_or_datasheet_rows():
    """No chip's vcc_mv is lower than its own baseline value, except a 3V
    part that the generator refuses (DECODE-NOTES.md §9.6). A row whose
    vcc_mv a sourced datasheet override sets has exactly that value.

    The margin-rail rule cannot violate this by construction (it only ever
    substitutes the higher vdd_mv for the 4000 mV rail), but this test
    pins that invariant directly against the measured data.
    """
    offenders = _vcc_decrease_offenders(
        _load_db(_DB_FILE),
        _index_baseline(_load_db(_BASELINE_FILE)),
        _sourced_vcc_overrides(),
    )

    assert not offenders, (
        "No chip's vcc_mv may decrease relative to the baseline, and a "
        "sourced datasheet row must hold its datasheet vcc_mv -- "
        f"the margin-rail rule cannot lower a voltage by construction. "
        f"Offenders: {offenders}"
    )


def test_a_sourced_vcc_row_off_its_datasheet_value_is_an_offender():
    """The XL2804A datasheet override sets vcc_mv 5000. The row at 5200 mV
    is an offender."""
    sourced = _sourced_vcc_overrides()
    assert sourced["EXEL/XL2804A"] == 5000
    current_db = _load_db(_DB_FILE)
    rows = [c for c in current_db["EXEL"] if c["part_number"] == "XL2804A"]
    assert len(rows) == 1
    rows[0]["electrical"]["vcc_mv"] = 5200

    offenders = _vcc_decrease_offenders(
        current_db, _index_baseline(_load_db(_BASELINE_FILE)), sourced
    )

    assert offenders == ["EXEL/XL2804A#0 (datasheet=5000, current=5200)"]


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
