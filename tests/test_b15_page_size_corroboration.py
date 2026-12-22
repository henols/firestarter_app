"""
Measured, in-tree refutation of the "bit 15 (`protect_on_after`) approximates
a page-write family marker" equivalence.

`firestarter/sdp_capability.py`'s docstring states: "Bit 15 is NOT a
page-write proxy: it disagrees with `page_size > 1` on 12 of the 84 entries."
This module is the test that enforces that statement.

The test does a per-row, single-value comparison: for each of the 84
`algorithm==13` `chip_database.json` entries (one JSON object per row), it
reads that row's own `programming.protect_on_after` (bit 15) and
`programming.infoic_page_size_raw` (raw upstream page_size) fields directly
and compares them.

**Measured result against the committed `chip_database.json`: 12 of 84
entries disagree.**

**Every disagreeing chip, named (12 total, `manufacturer/part_number`,
`protect_on_after` / `infoic_page_size_raw`):**

  1. `AMD/AM28C64A,AM28C64AE,AM28C64B,AM28C64BE`               -- False / 32
  2. `ATMEL/AT28PC64,AT28PC64E`                                -- False / 32
  3. `CATALYST(CSI)/CAT28C64A,CAT28C65`                        -- False / 32
  4. `CYPRESS/FM28V020`                                        -- False / 128
  5. `EXEL/XLE2865A,XLS2865A`                                  -- False / 32
  6. `EXEL/XLE28C16B,XLS28C16B`                                -- False / 16
  7. `EXEL/XLE28C64A,XLS28C64A`                                -- False / 64
  8. `FUJITSU/MB85R256H`                                       -- False / 256
  9. `NEC/UPD28C64`                                            -- False / 32
  10. `XICOR/X2816B,X2816C`                                    -- False / 16
  11. `XICOR/X2864AP`                                          -- False / 16
  12. `XICOR/X28C64(NonStandard),X28HC64(NonStandard)`         -- True / 1

Eleven of the twelve disagree in the direction `protect_on_after=False` with
`infoic_page_size_raw>1` (a multi-byte page-write part that bit 15 says has
no SDP command decoder) -- the reason a reader must not substitute page_size
for bit 15: these parts would be wrongly inferred SDP-capable if a reader
used `page_size > 1` as a stand-in for bit 15. One
disagrees the other way (`X28C64(NonStandard)`: `protect_on_after=True` with
`infoic_page_size_raw=1`, a byte-write part bit 15 says DOES have SDP).
"""

import json
from pathlib import Path

_FA_DIR = Path(__file__).parent.parent
_DB_FILE = _FA_DIR / "firestarter" / "data" / "chip_database.json"

_ALGORITHM_0X0D = 13

_EXPECTED_DISAGREEMENT_COUNT = 12


def _select_0x0d_chips(db: dict) -> list[tuple[str, dict]]:
    """Select every (manufacturer, chip) pair with programming.algorithm == 13."""
    selected = []
    for mfr, chips in db.items():
        for chip in chips:
            if chip["programming"]["algorithm"] == _ALGORITHM_0X0D:
                selected.append((mfr, chip))
    return selected


def _find_disagreements(
    pairs: list[tuple[str, bool, int]],
) -> list[str]:
    """Given a list of `(key, protect_on_after, infoic_page_size_raw)`
    triples, return the sorted list of `key`s where
    `protect_on_after != (infoic_page_size_raw > 1)`.

    Its `len(...)` is the disagreement count, and the returned list names every offender --
    never a bare integer with no way to audit which chips it counts.
    """
    return sorted(
        key
        for key, protect_on_after, page_size_raw in pairs
        if protect_on_after != (page_size_raw > 1)
    )


def _load_0x0d_protect_page_pairs() -> list[tuple[str, bool, int]]:
    """Read the real, committed chip_database.json and return
    `(manufacturer/part_number, protect_on_after, infoic_page_size_raw)`
    triples for all 84 algorithm==13 entries.

    Both fields are read with NO `.get()` default -- a missing key must
    raise `KeyError` loudly, never silently read as some fallback value that
    would make this test vacuously pass or fail.
    """
    db = json.loads(_DB_FILE.read_text(encoding="utf-8"))
    selected = _select_0x0d_chips(db)
    pairs = []
    for mfr, chip in selected:
        programming = chip["programming"]
        key = f"{mfr}/{chip['part_number']}"
        protect_on_after = programming["protect_on_after"]
        page_size_raw = programming["infoic_page_size_raw"]
        pairs.append((key, protect_on_after, page_size_raw))
    return pairs


# The real, measured refutation against the committed chip_database.json.


def test_all_84_entries_carry_both_fields_regression_check() -> None:
    """All 84 algorithm==13 entries must carry both `protect_on_after` and
    `infoic_page_size_raw` (enforced structurally by
    `_load_0x0d_protect_page_pairs`'s no-`.get()`-default reads raising
    `KeyError` on any missing key -- this test just confirms the load
    itself succeeds and counts 84)."""
    pairs = _load_0x0d_protect_page_pairs()
    assert len(pairs) == 84, (
        f"Expected exactly 84 algorithm==13 entries in chip_database.json, "
        f"found {len(pairs)}."
    )


def test_b15_disagrees_with_page_size_on_measured_count_of_84_entries() -> None:
    """The measured, fresh disagreement count between `protect_on_after`
    (bit 15) and `infoic_page_size_raw > 1` over the real 84-entry
    algorithm==13 bucket. Asserted as the literal MEASURED value (12) --
    see module docstring for the full named list of all 12 disagreeing
    chips."""
    pairs = _load_0x0d_protect_page_pairs()
    disagreeing_keys = _find_disagreements(pairs)

    assert len(disagreeing_keys) == _EXPECTED_DISAGREEMENT_COUNT, (
        f"Measured {len(disagreeing_keys)} disagreements between "
        f"protect_on_after and (infoic_page_size_raw > 1) over the 84 "
        f"algorithm==13 entries; expected {_EXPECTED_DISAGREEMENT_COUNT} "
        f"(one per-row comparison per entry). If this count has genuinely "
        f"changed, do NOT force it back to {_EXPECTED_DISAGREEMENT_COUNT} -- update "
        f"this literal to the new measured value and name every "
        f"disagreeing chip in the docstring, reasoning about whether the "
        f"change is a methodology artifact or a real upstream data change. "
        f"Disagreeing keys measured this run: {disagreeing_keys}"
    )

    # Every disagreeing chip must be one of the 12 named explicitly in this
    # module's docstring (an auditable list, not a bare count) -- this
    # cross-check fails loudly if the SET changes even while the COUNT
    # coincidentally stays 12.
    expected_keys = {
        "AMD/AM28C64A,AM28C64AE,AM28C64B,AM28C64BE",
        "ATMEL/AT28PC64,AT28PC64E",
        "CATALYST(CSI)/CAT28C64A,CAT28C65",
        "CYPRESS/FM28V020",
        "EXEL/XLE2865A,XLS2865A",
        "EXEL/XLE28C16B,XLS28C16B",
        "EXEL/XLE28C64A,XLS28C64A",
        "FUJITSU/MB85R256H",
        "NEC/UPD28C64",
        "XICOR/X2816B,X2816C",
        "XICOR/X2864AP",
        "XICOR/X28C64(NonStandard),X28HC64(NonStandard)",
    }
    assert set(disagreeing_keys) == expected_keys, (
        "The SET of disagreeing chips no longer matches this module's "
        "named docstring list, even though the count may still be 12. "
        f"Measured this run: {sorted(disagreeing_keys)}. "
        f"Expected (docstring): {sorted(expected_keys)}. "
        f"Symmetric difference: {set(disagreeing_keys) ^ expected_keys}."
    )
