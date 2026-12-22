"""
The shared corpus surface every sentinel module imports from, so that no
module builds its own database instance or its own operator double.

**REAL_DB.** One module-level `EpromDatabase(skip_local_override=True)` --
never `EpromDatabase()`, which silently reads a developer's
`~/.firestarter/database.json` override and makes every count in this module
machine-dependent. The sweep domain is the shipped database only: this module,
and every sentinel built on it, makes no claim about user-override entries.

**all_rows and the two-level trap.** `db.proms` maps a manufacturer key to a
*list* of chip records. A selector that scans the top level only
(`for row in db.proms: ...`) iterates manufacturer strings, never a chip
record, and every downstream filter built on it returns an empty set and
passes vacuously regardless of whether the real invariant holds. `all_rows`
descends two levels for exactly this reason.

**PART_NUMBERS.** 746 rows collapse to 677 distinct `part_number` values
because 65 part numbers appear on more than one row (multiple manufacturer
listings, or database quirks). `derive_plan(name, db)`
resolves every one of those duplicates to the same plan, so the corpus below
is keyed by name, not by row -- sweeping by row would derive and discard the
same plan up to several times over for no added coverage.

**The single reachable scope.** Every name is swept at exactly the ONE scope
`dev test` itself resolves for it: `"partial"` for a UV chip, `"full"`
otherwise (`dev_test`'s inlined scope rule, equivalent to `Plan.is_uv` over
all 677 names). `dev test` never derives a UV chip's `"full"` plan or a non-UV
chip's `"partial"` plan, so a corpus that swept both would prove properties
about plans nothing ever runs.

**plan_corpus caching.** `derive_plan` over the whole database measures
under a second, but every sentinel module imports this corpus,
and pytest collects every one of those modules in the same process. The
built mapping is cached in a module-level private variable on first call and
returned unchanged on every later call, so the cost is paid once per pytest
process rather than once per importing module.

**mock_operator.** Re-exported from `tests/fixtures/operator_doubles.py`,
the one copy of this double in the tree. Its fixed `check_eprom_id` return
value `(True, 0x1234)` mismatches most real chips' actual chip IDs, which
closes the destructive gate `run_plan` consults before every write or erase
call and makes roughly 1,383 of the corpus's 3,472 supported steps come back
SKIPPED rather than actually dispatched. A sweep built on this double
proves step-count alignment and NA-on-unsupported; it does not exercise
the write path on most chips.

**plan_with_steps and step.** `Plan` and `Step` are plain dataclasses with
no builder of their own. `plan_with_steps` assembles a `Plan` from bare
`Step` objects, following `tests/test_chip_test.py:1093`. `step` is a thin
`Step` builder because `Step.reason` is a required positional and a
hand-built counter-plan reads badly without a name for it.
"""

from __future__ import annotations

from firestarter.chip_test import Plan, Step, derive_plan, is_uv_eprom
from firestarter.database import EpromDatabase

from .fixtures.operator_doubles import mock_operator as mock_operator

REAL_DB = EpromDatabase(skip_local_override=True)


def all_rows(db: EpromDatabase) -> list[tuple[str, dict]]:
    """Every (manufacturer, chip_record) pair in the database, exhaustively."""
    rows = []
    for manufacturer, chips in db.proms.items():
        for chip in chips:
            rows.append((manufacturer, chip))
    return rows


# A part number that also names chips that program differently is refused as
# ambiguous, so each of those rows enters by the qualified name that selects it.
_QUALIFIED = REAL_DB.names_needing_qualifier()
PART_NUMBERS = tuple(
    sorted(
        {
            _QUALIFIED.get((mfr, chip["part_number"]), chip["part_number"])
            for mfr, chip in all_rows(REAL_DB)
        }
    )
)

_PLAN_CORPUS_CACHE = None


class _LookupCachingDatabase(EpromDatabase):
    """The shipped database with `find_chip_configs` cached per name.

    Used only to derive the corpus: `derive_plan` and `_reachable_scope`
    look the same name up three times, and each lookup scans every row.
    Each call returns a new list, so no caller shares one.
    """

    def __init__(self) -> None:
        super().__init__(skip_local_override=True)
        self._found: dict[str, list[tuple[dict, str]]] = {}

    def find_chip_configs(self, chip_name: str) -> list[tuple[dict, str]]:
        if chip_name not in self._found:
            self._found[chip_name] = super().find_chip_configs(chip_name)
        return list(self._found[chip_name])


def _reachable_scope(name: str, db: EpromDatabase) -> str:
    """`"partial"` for a UV chip, `"full"` otherwise -- the same rule
    `dev_test` inlines at its `derive_plan` call site, equivalent to
    `Plan.is_uv` over all 677 names."""
    full = db.get_eprom(name)
    return "partial" if full and is_uv_eprom(full) else "full"


def plan_corpus():
    """The whole sweep domain: every `PART_NUMBERS` name, each at its own
    single reachable scope, derived once and cached for the rest of the
    pytest process."""
    global _PLAN_CORPUS_CACHE
    if _PLAN_CORPUS_CACHE is None:
        db = _LookupCachingDatabase()
        _PLAN_CORPUS_CACHE = {
            name: derive_plan(name, db, write_scope=_reachable_scope(name, db))
            for name in PART_NUMBERS
        }
    return _PLAN_CORPUS_CACHE


def plan_with_steps(*steps, name="M8720", is_uv=False):
    """Build a `Plan` from bare `Step`s, following `test_chip_test.py:1093`."""
    return Plan(name=name, steps=list(steps), is_uv=is_uv)


def step(op, *, supported=True, reason="", **fields):
    """A thin `Step` builder. `Step.reason` is a required positional, and a
    hand-built counter-plan reads badly without it spelled as a keyword."""
    return Step(op=op, supported=supported, reason=reason, **fields)
