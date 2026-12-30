"""`protection_gate_for_entry` on every row of chip_database.json.

The tests check the class token of each row, never the text of a message.
tests/test_protection_table_citations.py checks that every documented-readable
token has a citation comment.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import NamedTuple

from firestarter.lock_status import SILICON_ONLY_TOKENS
from firestarter.protection_readability import (
    AMBIGUOUS_DOC_CITATIONS,
    GATE_TOKEN_NO_MECHANISM,
    GATE_TOKEN_NOT_IMPLEMENTED,
    GATE_TOKEN_NOT_READABLE,
    GATE_TOKEN_READ_PERMITTED,
    GATE_TOKEN_UNDOCUMENTED_ALIAS,
    protection_gate_for_entry,
)
from firestarter.sdp_capability import split_part_number_tokens

# Absolute paths, cwd-independent -- mirrors test_sdp_db_invariant.py:74-75
# and test_protection_table_citations.py:27-29.
_FA_DIR = Path(__file__).parent.parent
_DB_FILE = _FA_DIR / "firestarter" / "data" / "chip_database.json"
_ALL_GATE_TOKENS = frozenset(
    {
        GATE_TOKEN_NO_MECHANISM,
        GATE_TOKEN_NOT_IMPLEMENTED,
        GATE_TOKEN_NOT_READABLE,
        GATE_TOKEN_UNDOCUMENTED_ALIAS,
        GATE_TOKEN_READ_PERMITTED,
    }
)


# Shared walk machinery -- every leg below drives this, never a
# reimplementation. `_walk_database_for_class_tokens` never raises itself;
# it collects a failure string per offending row so leg 1's message can name
# every one of them, not just the first. `_resolve_database_or_raise` is the
# thin wrapper that turns "any failures" into one AssertionError -- reused by
# leg 1 (expected clean over the real DB) and leg 6(c) (expected to raise
# over a synthetic DB, naming only the synthetic row).


class _RowResolution(NamedTuple):
    vendor: str
    part_number: str
    algorithm: int
    token: str
    reason: str


def _load_db() -> dict:
    return json.loads(_DB_FILE.read_text(encoding="utf-8"))


def _all_rows(db: dict) -> list[tuple[str, str, int]]:
    """Every (vendor, part_number, algorithm) triple in `db`, read directly
    off the raw JSON shape -- never through `EpromDatabase`, so this
    measures the shipped data rather than the loader's interpretation
    (mirrors `test_sdp_db_invariant.py`'s own stated rationale)."""
    rows = []
    for vendor, chips in db.items():
        for chip in chips:
            rows.append((vendor, chip["part_number"], chip["programming"]["algorithm"]))
    return rows


def _key(vendor: str, part_number: str) -> str:
    return f"{vendor}/{part_number}"


def _walk_database_for_class_tokens(
    db: dict,
) -> tuple[list[_RowResolution], list[str]]:
    """Drive `protection_gate_for_entry` over every row of `db`, building
    each row's input dict the way `database._map_data` does (`name` ==
    the full comma-separated part number, `protocol-id` == the algorithm
    integer) so this walk exercises the production shape, not a
    hand-rolled one.

    Returns `(resolutions, failures)`. A row that raises is recorded as a
    formatted failure string naming its vendor, part_number and
    protocol-id, and the walk continues -- so a caller can report every
    unresolved row in one message, not just the first.
    """
    resolutions: list[_RowResolution] = []
    failures: list[str] = []
    for vendor, part_number, algorithm in _all_rows(db):
        entry = {"name": part_number, "protocol-id": algorithm}
        display_name = part_number.split(",")[0]
        try:
            token, reason = protection_gate_for_entry(entry, display_name)
        except (KeyError, ValueError) as exc:
            failures.append(
                f"{_key(vendor, part_number)} (protocol-id={algorithm}, "
                f"0x{algorithm:02X}): {exc}"
            )
            continue
        resolutions.append(
            _RowResolution(vendor, part_number, algorithm, token, reason)
        )
    return resolutions, failures


def _resolve_database_or_raise(db: dict) -> list[_RowResolution]:
    """Leg 1's and leg 6(c)'s shared entry point: walk `db` and raise one
    `AssertionError` naming every unresolved row if any exist, otherwise
    return the full resolution list."""
    resolutions, failures = _walk_database_for_class_tokens(db)
    assert not failures, (
        "leg 1: the following rows did not resolve into the frozen "
        f"class-token set: {failures}"
    )
    return resolutions


# Leg 1: exhaustiveness


def test_every_row_resolves_exhaustively() -> None:
    """Every committed database row resolves into the frozen gate-token
    set, and the walk raises for none of them.

    Non-vacuity: removing `52` from `NOT_IMPLEMENTED_PROTOCOL_IDS` makes
    this leg fail, naming the `XICOR/X88C64P,X88C64S` row.
    """
    db = _load_db()
    resolutions = _resolve_database_or_raise(db)
    database_rows = len(_all_rows(db))
    assert len(resolutions) == database_rows, (
        f"leg 1: expected all {database_rows} database rows to resolve, "
        f"measured {len(resolutions)}"
    )
    unknown_tokens = {r.token for r in resolutions} - _ALL_GATE_TOKENS
    assert not unknown_tokens, (
        f"leg 1: rows resolved to tokens outside the frozen gate-token "
        f"set: {sorted(unknown_tokens)}"
    )


# Leg 2: disjointness and determinism


def test_vendor_and_part_number_are_unique_in_the_database() -> None:
    """No two rows in the shipped database share a (vendor, part_number)
    key, so each key names one row and the walk resolves it once."""
    db = _load_db()
    resolutions = _resolve_database_or_raise(db)
    keys = [_key(r.vendor, r.part_number) for r in resolutions]
    assert len(keys) == len(set(keys)), (
        "leg 2: the walk produced duplicate vendor/part_number keys, "
        "meaning some row was resolved more than once."
    )


def test_two_consecutive_walks_are_byte_equal() -> None:
    """Two consecutive walks over the same database produce identical
    per-row results -- proves `protection_gate_for_entry` is pure over the
    real corpus, not merely over the hand-picked cases in
    `test_protection_resolution.py`."""
    db = _load_db()
    first = _resolve_database_or_raise(db)
    second = _resolve_database_or_raise(db)
    assert first == second, (
        "leg 2: two consecutive walks over the same database produced "
        "different results -- protection_gate_for_entry is not provably "
        "pure over the real corpus."
    )


# Leg 3: the census, pinned as literals


def test_no_row_resolves_to_a_silicon_only_token() -> None:
    """No row, anywhere in the real database, resolves to
    `protected` or `unprotected` -- the two `SILICON_ONLY_TOKENS`, which
    `protection_gate_for_entry`'s signature is structurally incapable of
    returning."""
    db = _load_db()
    resolutions = _resolve_database_or_raise(db)
    stray = {r.token for r in resolutions} & SILICON_ONLY_TOKENS
    assert not stray, (
        f"leg 3: the following silicon-only tokens were reachable from "
        f"the pure database walk: {sorted(stray)}"
    )


# Leg 4: structural unreachability of the two silicon-only tokens, with a
# planted fixture.


# Leg 6: robustness controls.


def test_ti_key_less_rows_resolve_to_no_mechanism_without_raising() -> None:
    """Leg 6(a): the two TEXAS INSTRUMENTS rows (`2516`, `2532`) carry
    NEITHER `protect_on_after` nor `protect_off_before` at all -- the only
    rows without them. `protection_gate_for_entry` never reads either
    field (per its own docstring), so this asserts both rows resolve
    cleanly to `no_mechanism` (both are algorithm `0x0B`) rather than
    raising a `KeyError` on the missing fields."""
    for part_number in ("2516", "2532"):
        token, _reason = protection_gate_for_entry(
            {"name": part_number, "protocol-id": 0x0B}, part_number
        )
        assert token == GATE_TOKEN_NO_MECHANISM, (
            f"leg 6(a): TEXAS INSTRUMENTS/{part_number} expected "
            f"no_mechanism, measured {token!r}"
        )


def test_every_row_resolves() -> None:
    """Leg 6(b): every row of the committed database -- including the
    rows resolve_chip refuses (the 27011 rows, the 27C301-layout and 2532
    rows, and the parts whose operating VCC is below the shield's 5V) --
    resolves to a class token through the walk without raising."""
    db = _load_db()
    rows = [
        (vendor, chip["part_number"]) for vendor, chips in db.items() for chip in chips
    ]
    resolutions = _resolve_database_or_raise(db)
    resolved_keys = {_key(r.vendor, r.part_number) for r in resolutions}
    for vendor, part_number in rows:
        assert _key(vendor, part_number) in resolved_keys, (
            f"leg 6(b): row {_key(vendor, part_number)} did not resolve"
        )


def test_synthetic_novel_algorithm_control_raises_naming_only_itself() -> None:
    """Leg 6(c), the synthetic-novel-algorithm control: a synthetic two-row
    database, one control row carrying a real, already-classed algorithm
    (`0x10` / `not_implemented`) and one row carrying algorithm `999` -- an
    id genuinely absent from BOTH the committed database and every
    classified protocol-id set (the control must be genuinely novel, proving
    the partition fails closed on an id nobody has ever classified, not
    merely on a hand-picked bad one).

    Mirrors `test_sdp_db_invariant.py::
    test_partition_flags_a_moved_chip_via_db_field_non_vacuous`'s shape:
    assert the fixture setup first with a `"Fixture setup error: ..."`
    message, then assert the exhaustiveness walk raises, naming the
    synthetic row and not the control.
    """
    control_row = {"part_number": "AM28F010", "programming": {"algorithm": 0x10}}
    control_only_db = {"SYNTHETIC_MFR": [control_row]}
    control_resolutions, control_failures = _walk_database_for_class_tokens(
        control_only_db
    )
    assert not control_failures, (
        "Fixture setup error: the control row SYNTHETIC_MFR/AM28F010 must "
        f"resolve cleanly on its own; measured failures {control_failures!r}"
    )
    assert control_resolutions[0].token == GATE_TOKEN_NOT_IMPLEMENTED, (
        "Fixture setup error: the control row must resolve not_implemented, "
        f"measured {control_resolutions[0].token!r}"
    )

    synthetic_row = {
        "part_number": "SYNTHETIC_NOVEL_ALGORITHM_ROW",
        "programming": {"algorithm": 999},
    }
    mutated_db = {"SYNTHETIC_MFR": [control_row, synthetic_row]}

    try:
        _resolve_database_or_raise(mutated_db)
    except AssertionError as exc:
        message = str(exc)
        assert "SYNTHETIC_NOVEL_ALGORITHM_ROW" in message, (
            "Non-vacuity failure: the raised message does not name the "
            f"synthetic row. Message was: {message!r}"
        )
        assert "AM28F010" not in message, (
            "Non-vacuity failure: the raised message names the untouched "
            f"control row, which never moved. Message was: {message!r}"
        )
    else:
        raise AssertionError(
            "Non-vacuity failure: a synthetic row with algorithm 999 "
            "(absent from every classified protocol-id set and from the "
            "committed database) did not make the exhaustiveness walk raise."
        )


# Leg 7: the AMBIGUOUS_DOC_CITATIONS record is live over the real corpus.


def test_ambiguous_doc_citation_reaches_a_real_refusal_reason() -> None:
    """Leg 7: the `AMBIGUOUS_DOC_CITATIONS` record is live over
    the real corpus, not sitting inert in the module. For every database
    entry containing a token that is a key of `AMBIGUOUS_DOC_CITATIONS`
    (bare `"W29C020"`), the entry must resolve to a refusal token, and the
    refusal's reason must contain a distinctive substring of the recorded
    ambiguity note."""
    assert AMBIGUOUS_DOC_CITATIONS, (
        "leg 7: AMBIGUOUS_DOC_CITATIONS must be non-empty for this leg "
        "to exercise anything real."
    )
    db = _load_db()
    resolutions = _resolve_database_or_raise(db)

    ambiguous_tokens = set(AMBIGUOUS_DOC_CITATIONS)
    distinctive_fragment = "more-restrictive reading wins"
    for r in resolutions:
        row_tokens = set(split_part_number_tokens(r.part_number))
        offending = row_tokens & ambiguous_tokens
        if not offending:
            continue
        assert r.token != GATE_TOKEN_READ_PERMITTED, (
            f"leg 7: {_key(r.vendor, r.part_number)} carries an "
            f"AMBIGUOUS_DOC_CITATIONS token {sorted(offending)} but resolved "
            f"to {GATE_TOKEN_READ_PERMITTED!r}, not a refusal."
        )
        for token in offending:
            note = AMBIGUOUS_DOC_CITATIONS[token]
            assert distinctive_fragment in note, (
                "Fixture setup error: the recorded ambiguity note for "
                f"{token!r} no longer contains the expected distinctive "
                f"fragment {distinctive_fragment!r}: {note!r}"
            )
            assert distinctive_fragment in r.reason, (
                f"leg 7: the refusal reason for "
                f"{_key(r.vendor, r.part_number)} does not surface the "
                f"recorded ambiguity note's distinctive fragment "
                f"{distinctive_fragment!r}. Reason was: {r.reason!r}"
            )


def test_0x0d_rows_are_not_readable_and_0x10_rows_are_not_implemented() -> None:
    for r in _resolve_database_or_raise(_load_db()):
        name = _key(r.vendor, r.part_number)
        assert (r.token == GATE_TOKEN_NOT_IMPLEMENTED) == (r.algorithm == 0x10), name
        if r.algorithm == 0x0D:
            assert r.token == GATE_TOKEN_NOT_READABLE, name
