"""`cli_handlers._canonical_part_number` names the alias that was in the socket.

The tests cover each alias of the database and the names of the filed `dev test`
issues in `tests/fixtures/part_number_delta.json`. The selector uses the same
order as `database.get_eprom_config`: the whole name, an alias, an alias without
its parentheses.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from firestarter.cli_handlers import _canonical_part_number
from tests.plan_corpus import REAL_DB, all_rows

_DELTA_PATH = Path(__file__).parent / "fixtures" / "part_number_delta.json"


def _load_delta() -> dict[str, Any]:
    return json.loads(_DELTA_PATH.read_text(encoding="utf-8"))


def _independently_strip_paren(value: str) -> str:
    """A second, independent parenthetical-stripper -- not imported from
    `database.py`, so this reference oracle cannot silently share a bug with
    the code it is checking."""
    return re.sub(r"\([^)]*\)", "", value).strip().lower()


def _alias_matching_token(part_number: str, token: str) -> str:
    """Independent reference lookup (never calls the selector): the
    comma-split element of `part_number` whose stripped, lower-cased form
    equals `token`'s, falling back to a paren-stripped comparison (some
    measured tokens, e.g. `at28c64b`, only match a same-row alias after
    ITS parenthetical is stripped -- `AT28C64B(Non-Standard)` -- because a
    different, unrelated row happens to carry the plain `AT28C64B` alias
    and `get_eprom_config`'s per-row rung order reaches this row first).
    Every alias row in the delta artifact is, by construction, one of
    `part_number`'s own comma-split elements under one of these two
    comparisons -- this function proves the selector picked THAT element,
    verbatim, rather than merely returning some string that happens to
    look plausible."""
    query = token.strip().lower()
    elements = [element.strip() for element in part_number.split(",")]
    for element in elements:
        if element.lower() == query:
            return element
    query_stripped = _independently_strip_paren(token)
    for element in elements:
        if _independently_strip_paren(element) == query_stripped:
            return element
    raise AssertionError(f"{token!r} is not an alias of {part_number!r}")


def _alias_matching_token_or_first(part_number: str, token: str) -> str:
    """Same as `_alias_matching_token`, plus the fallback rung: the
    first comma-split element, stripped, verbatim, when no alias matches
    even after paren-stripping."""
    query = token.strip().lower()
    elements = [element.strip() for element in part_number.split(",")]
    for element in elements:
        if element.lower() == query:
            return element
    query_stripped = _independently_strip_paren(token)
    for element in elements:
        if _independently_strip_paren(element) == query_stripped:
            return element
    return elements[0]


def _rung_of(part_number: str, token: str) -> int:
    """Descriptive-only classification (never consulted by the selector or
    the reference oracle) -- which of `get_eprom_config`'s three matching
    rungs this `(part_number, token)` pair exercises, for the rung-count
    non-vacuity assertion below."""
    query = token.strip().lower()
    if query == part_number.lower():
        return 1
    elements = [element.strip() for element in part_number.split(",")]
    if query in (element.lower() for element in elements):
        return 2
    return 3


def _assert_alias_sweep_matches_and_is_non_vacuous(aliases: list[dict]) -> None:
    assert aliases, "no alias rows to sweep -- the sweep would pass vacuously"

    rung_counts = {1: 0, 2: 0, 3: 0}
    for row in aliases:
        part_number = row["resolved_part_number"]
        token = row["token"]
        expected = _alias_matching_token(part_number, token)
        got = _canonical_part_number(part_number, token)
        assert got == expected, (token, part_number, got, expected)
        rung_counts[_rung_of(part_number, token)] += 1

    assert sum(rung_counts.values()) == len(aliases)
    assert rung_counts[2] > 0, (
        "rung two was never exercised -- the pin would be vacuous"
    )


def test_all_filed_issues_resolve_to_the_part_that_was_in_the_socket() -> None:
    """For all filed issues in the fixture, the selector's output names
    the part that was in the socket -- the token-matching alias where one
    exists, the first alias otherwise. Five of the 26 filed raw tokens are
    not lower-case (e.g. `W27E040`), so the case-insensitive comparison this
    asserts is load-bearing."""
    delta = _load_delta()
    filed_issues = delta["filed_issues"]
    assert filed_issues

    mismatches: list[tuple[int, str, str, str | None, str]] = []
    for row in filed_issues:
        part_number = row["resolved_part_number"]
        token = row["raw_token"]
        want = _alias_matching_token_or_first(part_number, token)
        got = _canonical_part_number(part_number, token)
        if got != want:
            mismatches.append((row["issue"], token, part_number, got, want))

    assert not mismatches, mismatches


def _database_aliases() -> list[dict]:
    return [
        {"resolved_part_number": chip["part_number"], "token": alias.strip()}
        for _mfg, chip in all_rows(REAL_DB)
        for alias in chip["part_number"].split(",")
    ]


def test_the_selector_returns_the_alias_that_matches_the_raw_token() -> None:
    _assert_alias_sweep_matches_and_is_non_vacuous(_database_aliases())


def test_the_selector_agrees_with_the_database_lookup_for_every_alias() -> None:
    disagreements = []
    for token in {row["token"] for row in _database_aliases()}:
        config, _manufacturer = REAL_DB.get_eprom_config(token)
        assert config is not None, token
        got = _canonical_part_number(config["part_number"], token)
        if got not in [a.strip() for a in config["part_number"].split(",")]:
            disagreements.append((token, config["part_number"], got))
    assert not disagreements, disagreements


def _assert_paren_alias_kept_verbatim(selector: Any) -> None:
    got = selector("DS1245AB(RW),DS1245Y(RW)", "DS1245AB")
    assert got == "DS1245AB(RW)", got


def test_a_parenthetical_alias_is_carried_verbatim() -> None:
    """The real selector's paren-stripped rung (rung three) returns
    the alias WITH its parentheses intact -- stripping would file two
    distinct database rows (the `(RW)` and `(TEST)` variants of the same
    DALLAS NVRAM) under one title."""
    _assert_paren_alias_kept_verbatim(_canonical_part_number)
