"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The `fw` options per release channel. A stable build has -i/--install,
-b/--board and -f/--force only. --firmware-version, --stable, --list and
--json exist on a pre-release build only: a stable build does not show them
and refuses them. --allow-newer-firmware exists on no build.

The options are registered at import, from the build's version, so each case
runs in a new process that reports the simulated version (`tests/fresh_cli.py`).
"""

from __future__ import annotations

import re

import pytest

from .fresh_cli import run_cli_fresh

_STABLE_VERSION = "3.3.1"
_PRERELEASE_VERSION = "3.3.1b10"

_PRERELEASE_ONLY = ("--firmware-version", "--stable", "--list", "--json")


def _options_shown(help_text: str) -> set[str]:
    """Every long and short option name in the Options: section of a help."""
    section = help_text.split("Options:\n", 1)[1]
    names: set[str] = set()
    for line in section.splitlines():
        if not line.startswith("  -"):
            continue  # a wrapped help line
        head = re.split(r"\s{2,}", line.strip())[0]  # e.g. "-b, --board [uno|...]"
        names.update(part.split()[0] for part in head.split(", "))
    return names


def test_stable_help_shows_install_board_and_force_only() -> None:
    result = run_cli_fresh(_STABLE_VERSION, "fw", "--help")
    assert result.exit_code == 0
    assert _options_shown(result.output) == {
        "-i",
        "--install",
        "-b",
        "--board",
        "-f",
        "--force",
        "--help",
    }
    assert "--list" not in result.output
    assert "--stable" not in result.output


@pytest.mark.parametrize(
    "argv",
    [
        ("--firmware-version", "3.3.1"),
        ("--stable",),
        ("--list",),
        ("--json",),
    ],
)
def test_stable_refuses_a_prerelease_only_option(argv: tuple[str, ...]) -> None:
    result = run_cli_fresh(_STABLE_VERSION, "fw", *argv)
    assert result.exit_code == 2
    assert f"No such option '{argv[0]}'" in result.output


def test_prerelease_help_shows_the_prerelease_options() -> None:
    result = run_cli_fresh(_PRERELEASE_VERSION, "fw", "--help")
    assert result.exit_code == 0
    shown = _options_shown(result.output)
    for option in ("-i", "-b", "-f", *_PRERELEASE_ONLY):
        assert option in shown


@pytest.mark.parametrize("version", [_STABLE_VERSION, _PRERELEASE_VERSION])
def test_no_build_has_allow_newer_firmware(version: str) -> None:
    help_result = run_cli_fresh(version, "fw", "--help")
    assert "--allow-newer-firmware" not in help_result.output
    result = run_cli_fresh(version, "fw", "--allow-newer-firmware")
    assert result.exit_code == 2
    assert "No such option '--allow-newer-firmware'" in result.output
