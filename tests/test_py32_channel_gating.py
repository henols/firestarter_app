"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Channel gating of the MicroPetal board, proven both ways: a stable build does
not offer `--board micropetal`, a pre-release build does.

**Why a subprocess.** `firestarter.channel.is_prerelease_build()` imports
`firestarter` *inside* the function body, so it re-reads
`firestarter.__version__` on every call and is straightforwardly
monkeypatchable in-process. But `firestarter/cli_handlers.py`'s
`_BOARD_CHOICES` is computed exactly once, at import time, from that same
version. An in-process monkeypatch of `firestarter.__version__` after
`cli_handlers` has already been imported in this test process would flip the
service-layer choke point (`channel.py`) while leaving the CLI surface stale
at whatever version was current the first time `cli_handlers` was imported.
That is a test that would pass, but for the wrong reason.

One subprocess per simulated version makes the import-time computation a
structural fact instead of an assertion about a mock: `firestarter.__version__`
is assigned *before* `firestarter.cli_handlers` is ever imported in that
child process, and the child's own preamble asserts as much (see
`tests/fresh_cli.py`).

**Why not a module-reload approach.** Re-executing `cli_handlers`'s module
body in place re-evaluates every `@click.option` decorator and rebuilds the
Click command objects, but `cli.py`'s `@cli.group()` / `add_command()` wiring
still holds references to the *old* command objects. A test built on a
module-reload approach would silently assert against a stale command object.

**Determinism.** No assertion reaches the network or an attached device. This
module carries no skip marker of any kind.
"""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from firestarter import cli_handlers
from firestarter.firmware import FirmwareManager

from .conftest import make_app_context
from .fresh_cli import run_cli_fresh

# Every version string used by this module's tests is a literal below, not
# read from `firestarter.__version__` -- the point is to simulate a channel,
# not observe whichever one this checkout currently is.
_STABLE_VERSION = "3.0.0"
_PRERELEASE_VERSION = "3.0.0b1"

# Simulated stable (`__version__ = "3.0.0"`)


def test_simulated_stable_board_choices() -> None:
    """Stable: micropetal is not a `--board` choice."""
    result = run_cli_fresh(_STABLE_VERSION, "fw", "--help")
    assert result.board_choices == ["uno", "uno328pb", "leonardo"]


def test_simulated_stable_help_omits_micropetal() -> None:
    result = run_cli_fresh(_STABLE_VERSION, "fw", "--help")
    assert "micropetal" not in result.output


def test_simulated_stable_board_choice_rejects_micropetal() -> None:
    """Click's own `Choice` rejection -- proves the board is genuinely absent
    from the choice set, not merely hidden from `--help`."""
    result = run_cli_fresh(_STABLE_VERSION, "fw", "--board", "micropetal", "--list")
    assert result.exit_code == 2


def test_simulated_stable_help_names_no_prerelease_version() -> None:
    result = run_cli_fresh(_STABLE_VERSION, "fw", "--help")
    assert "3.1.0b2" not in result.output


# Simulated pre-release (`__version__ = "3.0.0b1"`)


def test_simulated_prerelease_board_choices() -> None:
    result = run_cli_fresh(_PRERELEASE_VERSION, "fw", "--help")
    assert result.board_choices == ["uno", "uno328pb", "leonardo", "micropetal"]


@pytest.mark.parametrize("version", [_STABLE_VERSION, _PRERELEASE_VERSION])
@pytest.mark.parametrize(
    "argv",
    [
        ("fw", "--board", "py32f071", "--list"),
        ("fw", "--board", "micropetal_uno", "--list"),
    ],
)
def test_retired_board_ids_are_refused(version: str, argv: tuple[str, ...]) -> None:
    """`py32f071` is retired and `micropetal_uno` is now `micropetal`. Neither
    old id is a `--board` choice on any build."""
    result = run_cli_fresh(version, *argv)
    assert result.exit_code == 2


@pytest.mark.parametrize("option", ["--usb-id", "--dfu-probe"])
def test_retired_dfu_options_do_not_exist(option: str) -> None:
    """The USB DFU install path is gone, so even a pre-release build has no
    DFU options."""
    result = run_cli_fresh(_PRERELEASE_VERSION, "fw", "--help")
    assert option not in result.output


# Import-time by construction -- ROADMAP Criterion 5's explicit assertion


def test_board_choices_are_computed_at_import_not_cached_across_a_version_change() -> (
    None
):
    """ROADMAP Criterion 5, quoted verbatim: "...with an explicit assertion
    that `_BOARD_CHOICES` is computed at import time, not cached stale across
    a version change."

    Proved *by construction*, not by inspecting `cli_handlers.py`'s source:
    one process per simulated version, `firestarter.cli_handlers` imported
    exactly once in each, after `firestarter.__version__` is set, guarded by
    that child's own `sys.modules` pre-assertion (see `tests/fresh_cli.py`). The
    two children's `--board` choices are therefore not the same list
    re-read twice -- they are two independent import-time computations from
    two independent processes, one per simulated channel.

    A stronger-sounding in-process alternative -- monkeypatch the version,
    then force `_BOARD_CHOICES` to recompute -- is weaker here: there is no
    in-process way to force that recomputation without a module-reload
    approach, which this module's own docstring already rejects, because it
    would rebuild Click's command objects while `cli.py` still held
    references to the old ones.
    """
    stable = run_cli_fresh(_STABLE_VERSION, "fw", "--help")
    prerelease = run_cli_fresh(_PRERELEASE_VERSION, "fw", "--help")

    assert stable.board_choices != prerelease.board_choices
    assert len(stable.board_choices) == 3
    assert "micropetal" not in stable.board_choices
    assert len(prerelease.board_choices) == 4
    assert "micropetal" in prerelease.board_choices


# In-process: what `fw --list` asks the firmware manager for, per channel


@pytest.mark.parametrize(
    ("pre_enabled", "expected_filter"), [(False, "stable"), (True, "all")]
)
def test_list_channel_filter_follows_the_build_channel(
    monkeypatch: pytest.MonkeyPatch, pre_enabled: bool, expected_filter: str
) -> None:
    """A stable build lists stable releases only; a pre-release build lists all."""
    monkeypatch.setattr(cli_handlers, "_PRE_CHANNEL_ENABLED", pre_enabled)
    fw_manager = Mock(spec=FirmwareManager)
    fw_manager.list_releases.return_value = []
    result = CliRunner().invoke(
        cli_handlers.cli,
        ["fw", "--list"],
        obj=make_app_context(firmware_manager=fw_manager),
    )
    assert result.exit_code == 0
    assert fw_manager.list_releases.call_args.kwargs["channel_filter"] == (
        expected_filter
    )
