"""Exhaustive host-side proof that FLAG_CAN_ERASE for algorithm 13
(0x0D / EEPROM_POLL) is SCOPED: this module walks every row in the
generated database and asserts that the algorithm-13 rows carry the bit
exactly when they have the /OE Chip Erase (catalog `can_erase` without the
software data protection facts), and that every other row
follows the general rule.

**Anti-vacuity rule, stated up front (the same trap
`test_page_size_invariants.py`'s own selector docstring documents):** the
generated database (`EpromDatabase.proms`) is a mapping of manufacturer to
a *list* of chip records, never a flat list of chips. A selector that scans
the top level only (`for row in db.proms: ...`) iterates manufacturer
*keys* (strings) or, at best, the per-manufacturer *lists* -- it never
reaches a chip record, so every downstream filter on it returns an empty
set and every assertion built on that set passes vacuously, regardless of
whether the real invariant holds. Every leg below goes through
`_select_algorithm_13_rows`, which descends two levels for exactly this
reason.

Rows are keyed by `part_number`. There is **no** `name` key in the
generated database (that key exists only in the full-data view
`EpromDatabase.get_eprom` returns, not in the raw `proms` structure this
module reads).

The capability bit is derived at *conversion* time
(`EpromDatabase.convert_to_programmer`), not stored as a raw JSON field --
`_map_data` produces the intermediate `electrical-type` full-data view,
and `convert_to_programmer` is what actually computes `flags &
FLAG_CAN_ERASE`. Every leg below therefore converts each row through both
calls rather than reading `chip["programming"]` directly; reading raw JSON
would miss the derivation entirely and could not detect a regression in
`convert_to_programmer` itself.

The shared `tests.plan_corpus.REAL_DB`, an
`EpromDatabase(skip_local_override=True)` instance, is used throughout, so
a developer's own `~/.firestarter/database.json` override can never change
any of the rows checked here.

Coverage (4 legs):
  1. The algorithm-13 selector reaches chip records: it returns rows both
     with and without the /OE Chip Erase, so no leg below can pass on an
     empty set.
  2. An algorithm-13 row carries the erase capability bit after conversion
     exactly when it has the /OE Chip Erase.
  3. Every row that is NOT algorithm 13 has a bit value matching the
     general rule (set when electrical type is erasable AND algorithm
     is not 5, clear otherwise) -- the scope proof, expressed from the
     rule, not from a snapshot.
  4. Algorithm-5 rows (a distinct, non-empty population) still never carry
     the bit -- a named hardware-damage guard, not a duplicate of leg 3.

Reachability (each leg fails against a local mutation of
`firestarter/database.py`):
  - Leg 2 fails when algorithm 13 is added to the exclusion tuple
    (`if algo not in (5,):` -> `if algo not in (5, 13):`), so algorithm
    13 never carries the bit.
  - Legs 3 and 4 do not see that mutation (it only touches algorithm 13,
    and both legs scan algorithm != 13 rows); they fail when the exclusion
    is dropped entirely (`if algo not in (5,):` -> `if True:`), which flips
    all algorithm-5 rows to bit=True.
  - Leg 1 does not depend on FLAG_CAN_ERASE at all, so neither mutation
    touches it. It fails against a top-level-only scan, which returns no
    rows -- exactly the vacuous-pass failure mode described above.
"""

from firestarter.constants import FLAG_CAN_ERASE
from firestarter.database import EpromDatabase

from .plan_corpus import REAL_DB, all_rows

_ALGORITHM_0X0D = 13
_ALGORITHM_FLASH4 = 5

_ERASABLE_ELECTRICAL_TYPES = ("EEPROM", "Flash/EEPROM")


def _select_algorithm_13_rows(db: EpromDatabase) -> list[tuple[str, dict]]:
    """Select every (manufacturer, chip_record) pair with
    `programming.algorithm == 13`.

    `db.proms` is `{manufacturer: [chip_record, ...]}` -- a top-level scan
    over `db.proms` (rather than this nested per-chip descent) iterates
    manufacturer keys or per-manufacturer lists, never a chip record, and
    would make every downstream assertion pass vacuously. See the module
    docstring's anti-vacuity rule.
    """
    selected = []
    for manufacturer, chips in db.proms.items():
        for chip in chips:
            if chip.get("programming", {}).get("algorithm") == _ALGORITHM_0X0D:
                selected.append((manufacturer, chip))
    return selected


def _erase_capability_bit(db: EpromDatabase, manufacturer: str, chip: dict) -> bool:
    """Convert `chip` through the real `_map_data` -> `convert_to_programmer`
    pipeline and return whether the erase capability bit is set on the wire.

    This does not read `chip["programming"]` or
    `chip["electrical"]` directly -- the bit is a DERIVED value, computed
    only at `convert_to_programmer` time, and reading raw JSON would miss a
    regression in that derivation entirely.
    """
    full = db._map_data(chip, manufacturer)
    wire = db.convert_to_programmer(full)
    return bool(wire["flags"] & FLAG_CAN_ERASE)


# Leg 1: the selector reaches chip records on both sides of the
# Chip Erase split.


def _has_oe_chip_erase(chip: dict) -> bool:
    prog = chip.get("programming", {})
    return prog.get("can_erase") is True and (
        prog.get("oe_chip_erase") is True
        or not (prog.get("protect_off_before") or prog.get("protect_on_after"))
    )


def test_algorithm_13_selector_reaches_rows_with_and_without_the_oe_chip_erase() -> (
    None
):
    """Every other leg filters `_select_algorithm_13_rows`; an empty or
    one-sided selection would let those legs pass vacuously."""
    split = {_has_oe_chip_erase(chip) for _, chip in _select_algorithm_13_rows(REAL_DB)}
    assert split == {True, False}


# Leg 2: every algorithm-13 row with the /OE Chip Erase carries the bit.


def test_every_algorithm_13_row_with_the_oe_chip_erase_carries_the_bit() -> None:
    offenders = [
        f"{mfr}/{chip['part_number']}"
        for mfr, chip in _select_algorithm_13_rows(REAL_DB)
        if _has_oe_chip_erase(chip) and not _erase_capability_bit(REAL_DB, mfr, chip)
    ]
    assert not offenders, (
        f"every algorithm-13 row with the /OE Chip Erase must carry the "
        f"erase capability bit after conversion; rows missing it: {offenders}"
    )


def test_no_algorithm_13_row_without_the_oe_chip_erase_carries_the_bit() -> None:
    """The firmware erase puts VH on /OE. A part whose datasheet does not rate
    /OE for it must never get the flag."""
    carrying = [
        f"{mfr}/{chip['part_number']}"
        for mfr, chip in _select_algorithm_13_rows(REAL_DB)
        if not _has_oe_chip_erase(chip) and _erase_capability_bit(REAL_DB, mfr, chip)
    ]
    assert not carrying, carrying


# Leg 3: no non-algorithm-13 row's bit moved -- the scope proof.


def test_no_non_algorithm_13_row_gained_the_erase_capability_bit() -> None:
    """For every row that is NOT algorithm 13, the bit must match the
    general rule: set when electrical type is erasable AND algorithm is
    not 5, clear otherwise. Expressed from the rule itself (not from a
    recaptured snapshot of today's output), so this leg states the
    invariant rather than merely freezing whatever the code currently does.
    """
    offenders = []
    for mfr, chip in all_rows(REAL_DB):
        algo = chip.get("programming", {}).get("algorithm")
        if algo == _ALGORITHM_0X0D:
            continue
        etype = chip.get("electrical", {}).get("type", "")
        expected = etype in _ERASABLE_ELECTRICAL_TYPES and algo != _ALGORITHM_FLASH4
        actual = _erase_capability_bit(REAL_DB, mfr, chip)
        if actual != expected:
            offenders.append(
                f"{mfr}/{chip.get('part_number', '?')}: algorithm={algo} "
                f"electrical_type={etype!r} expected_bit={expected} "
                f"actual_bit={actual}"
            )
    assert not offenders, (
        f"non-algorithm-13 rows must match the pre-change erase-capability "
        f"rule exactly; offenders: {offenders}"
    )


# Leg 4: algorithm-5 hazard guard, named separately from leg 3.


def test_algorithm_5_rows_still_do_not_carry_the_erase_capability_bit() -> None:
    """Setting the erase capability bit for algorithm 5 (flash4) routes the
    firmware write-init into an erase that energises the VPP boost
    regulator (CTRL_VPP_REGULATOR_ENABLE) on a 5V-only part -- a
    hardware-damage hazard, not merely a scope violation. This is a named
    leg, separate from leg 3's generic scope proof, and it asserts the
    algorithm-5 population is non-empty FIRST so it cannot silently pass
    over an empty set.
    """
    algo5_rows = [
        (mfr, chip)
        for mfr, chip in all_rows(REAL_DB)
        if chip.get("programming", {}).get("algorithm") == _ALGORITHM_FLASH4
    ]
    assert len(algo5_rows) > 0, (
        "expected a non-zero population of algorithm-5 (flash4) rows in the "
        "database -- an empty set here would make the assertion below pass "
        "vacuously"
    )

    offenders = [
        f"{mfr}/{chip.get('part_number', '?')}"
        for mfr, chip in algo5_rows
        if _erase_capability_bit(REAL_DB, mfr, chip)
    ]
    assert not offenders, (
        f"algorithm-5 (flash4) rows must NEVER carry the erase capability "
        f"bit -- setting it routes eeprom28c-style erase into a 5V-only "
        f"part's VPP regulator; offenders: {offenders}"
    )


# Leg 5: AT28C256 write_scope="full" plan shape, pinned.
