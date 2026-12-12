"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Phase 127 Plan 127-07 (HOST-05 / D-05 / D-06): covers `PyusbMissingError`'s
de-pragma'd branch in-process, and proves in a subprocess that the CLI
survives pyusb's genuine absence.

Two independent mechanisms, for two independent reasons:

* A subprocess contributes nothing to the parent pytest process's
  `--cov-fail-under=70` coverage run (coverage.py only instruments the
  process it is attached to), so the two statements the removed
  `# pragma: no cover` used to hide need an **in-process** monkeypatch of
  `sys.modules` to be measured at all.
* Conversely, only a genuine subprocess absence -- with `usb` and `usb.*`
  blocked at `sys.meta_path` before the CLI is even imported -- proves the
  import *graph* is clean. An in-process `sys.modules` poke only
  *simulates* absence: an eager top-level `import usb` anywhere in the
  import graph would already have succeeded before the fixture ran, which
  is precisely the regression this half exists to catch. `_BOARD_CHOICES` /
  `_PY32_ENABLED` in `cli_handlers.py` are computed once at import time
  (127-RESEARCH.md Q4), so an in-process poke after this test process has
  already imported `cli_handlers` proves nothing about a *fresh* process's
  import graph.

pyusb is a default dependency, so its absence means a broken installation.
The message this module asserts on names `pip install 'pyusb`, `udev` and
`WinUSB`.
"""

from __future__ import annotations

import functools
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from firestarter import py32_dfu

_APP_DIR = Path(__file__).parent.parent

# In-process half (Task 1): covers the two statements the removed
# `# pragma: no cover` used to hide, and pins `PyusbMissingError`'s shape.


def test_require_usb_raises_pyusb_missing_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_require_usb()` raises the concrete `PyusbMissingError` subclass -- not a
    bare `ImportError`, not `DfuError` generically -- when `usb.core` cannot be
    imported."""
    monkeypatch.setitem(sys.modules, "usb", None)
    monkeypatch.setitem(sys.modules, "usb.core", None)
    with pytest.raises(py32_dfu.PyusbMissingError) as excinfo:
        py32_dfu._require_usb()
    assert type(excinfo.value) is py32_dfu.PyusbMissingError


def test_pyusb_missing_error_message_substrings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The message says how to install pyusb and how to reach the device."""
    monkeypatch.setitem(sys.modules, "usb", None)
    monkeypatch.setitem(sys.modules, "usb.core", None)
    with pytest.raises(py32_dfu.PyusbMissingError) as excinfo:
        py32_dfu._require_usb()
    message = str(excinfo.value)
    assert "pip install 'pyusb" in message
    assert "udev" in message
    assert "WinUSB" in message


def test_pyusb_missing_error_under_pipx_says_pipx_inject(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """In a pipx venv, `pip install` reaches the wrong environment, so the hint
    is `pipx inject` with the name of the pipx venv."""
    venv = tmp_path / "firestarter"
    venv.mkdir()
    (venv / "pipx_metadata.json").write_text("{}")
    monkeypatch.setattr(sys, "prefix", str(venv))
    monkeypatch.setitem(sys.modules, "usb", None)
    monkeypatch.setitem(sys.modules, "usb.core", None)
    with pytest.raises(py32_dfu.PyusbMissingError) as excinfo:
        py32_dfu._require_usb()
    message = str(excinfo.value)
    assert "pipx inject firestarter 'pyusb>=1.3.1,<2'" in message
    assert "pip install" not in message


def test_pyusb_missing_error_outside_pipx_says_pip_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A venv without pipx metadata gets the plain `pip install` hint."""
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    monkeypatch.setitem(sys.modules, "usb", None)
    monkeypatch.setitem(sys.modules, "usb.core", None)
    with pytest.raises(py32_dfu.PyusbMissingError) as excinfo:
        py32_dfu._require_usb()
    message = str(excinfo.value)
    assert "pip install 'pyusb>=1.3.1,<2'" in message
    assert "pipx" not in message


def test_pyusb_missing_error_chains_the_import_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`raise ... from exc` survived -- `__cause__` is the original `ImportError`,
    which is the diagnostic a user's traceback depends on."""
    monkeypatch.setitem(sys.modules, "usb", None)
    monkeypatch.setitem(sys.modules, "usb.core", None)
    with pytest.raises(py32_dfu.PyusbMissingError) as excinfo:
        py32_dfu._require_usb()
    assert isinstance(excinfo.value.__cause__, ImportError)


def test_pyusb_missing_error_is_a_dfu_error() -> None:
    """`_install_with_dfu`'s `except DfuError` still catches `PyusbMissingError`
    and converts it to `FirmwareOperationError` -- a one-line structural
    assertion that keeps the error-to-exit-code chain honest."""
    assert issubclass(py32_dfu.PyusbMissingError, py32_dfu.DfuError)


_CHILD_PROGRAM_TEMPLATE = '''
import importlib.abc
import json
import sys


class _UsbBlocker(importlib.abc.MetaPathFinder):
    """Raises rather than deferring. Returning None from find_spec would only
    defer to the next finder and let a genuinely installed pyusb through --
    silently making this test vacuous wherever pyusb is installed."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname == "usb" or fullname.startswith("usb."):
            raise ModuleNotFoundError(f"blocked: {fullname}", name=fullname)
        return None


sys.meta_path.insert(0, _UsbBlocker())
# Load-bearing: pyusb is a default dependency, so it is genuinely installed and
# may already be imported.
for _name in [m for m in list(sys.modules) if m == "usb" or m.startswith("usb.")]:
    del sys.modules[_name]

# Prove the blocker actually blocks BEFORE the CLI is imported -- a broken
# blocker must surface as a child failure, never as a silently passing test.
try:
    import usb  # noqa: F401

    raise SystemExit("blocker did not raise for import usb -- see find_spec")
except ModuleNotFoundError:
    pass

from firestarter import firmware as _firmware_module


class _EmptyReleasesResponse:
    def json(self):
        return []

    def raise_for_status(self):
        return None

    headers: dict = {}


def _return_empty_releases_response(*_args, **_kwargs):
    return _EmptyReleasesResponse()


_firmware_module.requests.get = _return_empty_releases_response

from click.testing import CliRunner
from firestarter.cli_handlers import cli

runner = CliRunner()
result = runner.invoke(cli, __ARGV_JSON__)

print(
    json.dumps(
        {
            "exit_code": result.exit_code,
            "output": result.output,
            "usb_modules": sorted(
                m for m in sys.modules if m == "usb" or m.startswith("usb.")
            ),
        }
    )
)
'''


@dataclass(frozen=True)
class _BlockedCliResult:
    exit_code: int
    output: str
    usb_modules: tuple[str, ...]


@functools.lru_cache(maxsize=None)  # noqa: UP033 -- keeps the explicit-cache idiom
def _run_blocked_cli(argv: tuple[str, ...]) -> _BlockedCliResult:
    """Run `argv` against the real CLI in a subprocess where `usb` is genuinely
    unimportable, and return its exit code, output, and post-run `usb*` module
    list.

    A subprocess is required, not an in-process monkeypatch: `cli_handlers.py`'s
    `_BOARD_CHOICES` / `_PY32_ENABLED` are computed once at **import** time
    (Q4, `127-RESEARCH.md`), so an in-process poke of `sys.modules` after this
    test process has already imported `cli_handlers` would prove nothing about
    a fresh process's import graph.

    Cached per `argv` because each invocation here is cheap and independent -- no
    two tests need the identical argv's result composed differently.
    """
    program = _CHILD_PROGRAM_TEMPLATE.replace("__ARGV_JSON__", json.dumps(list(argv)))
    completed = subprocess.run(
        [sys.executable, "-c", program],
        cwd=str(_APP_DIR),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert completed.returncode == 0, (
        f"child process for argv={argv!r} exited {completed.returncode} -- "
        f"this is a blocker/setup failure, not a CLI assertion failure:\n"
        f"--- stderr ---\n{completed.stderr}\n--- stdout ---\n{completed.stdout}"
    )
    last_line = completed.stdout.strip().splitlines()[-1]
    payload = json.loads(last_line)
    return _BlockedCliResult(
        exit_code=payload["exit_code"],
        output=payload["output"],
        usb_modules=tuple(payload["usb_modules"]),
    )


def test_fw_help_exits_zero_with_py32_options_advertised() -> None:
    """`fw --help` exits 0 with pyusb genuinely unreachable.

    Whether the py32 surface is ADVERTISED depends on the build channel, so
    this asserts per channel rather than assuming one. `py32f071` is in
    `channel.BETA_ONLY_BOARDS`, so a stable build hides `--usb-id` while a
    pre-release build shows it. Either way the command must still work: that
    is what this test is really about.
    """
    from firestarter.channel import is_prerelease_build

    result = _run_blocked_cli(("fw", "--help"))
    assert result.exit_code == 0
    assert "--board" in result.output
    if is_prerelease_build():
        assert "--usb-id" in result.output
    else:
        assert "--usb-id" not in result.output


def test_fw_list_exits_zero_with_header_row() -> None:
    """`fw --list` exits 0 offline (the HTTP seam is stubbed in the child) and
    prints the header row's column labels. No assertion is made about the
    number of rows."""
    result = _run_blocked_cli(("fw", "--list"))
    assert result.exit_code == 0
    assert "Version" in result.output
    assert "Channel" in result.output
    assert "Published" in result.output
    assert "Asset URL" in result.output


@pytest.mark.parametrize("argv", [("fw", "--help"), ("fw", "--list")])
def test_nothing_imported_usb(argv: tuple[str, str]) -> None:
    """The sharpest assertion in this module: after either invocation, the
    child's `usb*` `sys.modules` list is empty. An eager top-level `import
    usb` anywhere in the import graph would have had to raise; a
    lazily-guarded one leaves no trace."""
    result = _run_blocked_cli(argv)
    assert result.usb_modules == ()


def test_firestarter_help_exits_zero_under_the_blocker() -> None:
    """The top-level group (not the `fw` subcommand) exits 0 under the same
    blocker -- the smoke path `ci.yml` already runs, now proven
    pyusb-independent."""
    result = _run_blocked_cli(("--help",))
    assert result.exit_code == 0


def test_fw_dfu_probe_surfaces_the_install_hint_at_the_cli() -> None:
    """The operator-facing absence path: `fw --dfu-probe` under the blocker
    exits non-zero and its output contains the install and access hints --
    proving `PyusbMissingError` reaches the CLI surface
    through `DfuError` -> `FirmwareOperationError` -> `ClickException`, not
    only the library API. No exact exit code is asserted."""
    from firestarter.channel import is_prerelease_build

    result = _run_blocked_cli(("fw", "--dfu-probe"))
    assert result.exit_code != 0
    if not is_prerelease_build():
        # A stable build never registers --dfu-probe at all, because py32f071
        # is beta-only, so Click rejects it at parse time and pyusb is never
        # consulted. There is no install hint to surface on this channel, and
        # the absence is the correct operator-facing behaviour.
        assert "no such option: --dfu-probe" in result.output
        return
    assert "pip install 'pyusb" in result.output
    assert "udev" in result.output
    assert "WinUSB" in result.output
