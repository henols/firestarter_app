"""Tests for the ``write_eprom`` ``pulse_us`` override and the ``--pulse-us``
CLI option.

The first four tests drive ``write_eprom`` directly (no CLI). They prove that
the override rides the existing ``"pulse-delay"`` DB-dict key onto the wire,
with no new key and no mutation of the caller's dict. ``database.py``'s
``convert_to_programmer`` always emits ``"pulse-delay"``, so the override
replaces a value and adds no wire field. The override goes into a shallow
copy, so a caller that reuses its programmer dict for a second chip in a
batch loop is unaffected.

The other tests are ``click.testing.CliRunner`` cases: the end-to-end CLI
path, the ``click.IntRange(1, 65535)`` bounds that refuse at parse time with
exit 2, a refusal that opens no port, the mandatory report line, a bare
``write`` with no flag, and the write-only scope. They use a REAL
``EpromOperator``, not a ``Mock``, because they prove a value reaches the
composed wire ``command_dict``, which only a real ``EpromOperator`` composes.

**Real chip used:** ``w27c512`` (``W27C512,W27E512`` in
``firestarter/data/chip_database.json``, algorithm 7 / protocol ``0x07``
EPROM_STD, database ``pulse-delay`` value 100 us) -- the same real 27C
part ``tests/test_write_response_budget.py`` uses, and the shared
"non-0x0D" fixture chip in ``tests/test_write_skip_sdp_unlock.py``.
"""

from __future__ import annotations

import copy
import logging
from unittest.mock import Mock

from click.testing import CliRunner

from firestarter.chip_resolver import resolve_chip
from firestarter.cli_handlers import AppContext, cli
from firestarter.config import ConfigManager
from firestarter.database import EpromDatabase
from firestarter.eprom_info import EpromConsolePresenter
from firestarter.eprom_operations import EpromOperator
from firestarter.firmware import FirmwareManager
from firestarter.hardware import HardwareManager

from .conftest import connect_via, fresh_serial_and_comm, write_success_frames
from .conftest import make_app_context as _make_app_context

# Real 27C part used throughout this module -- see the module docstring.
_REAL_27C_CHIP = "w27c512"


def _w27c512_programmer_dict() -> dict:
    """A real w27c512 programmer dict via resolve_chip (protocol 0x07 / algorithm 7)."""
    db = EpromDatabase(skip_local_override=True)
    return resolve_chip(_REAL_27C_CHIP, db=db)


def _drive_write_for_pulse_override(
    tmp_path,
    make_comm,
    fake_serial,
    eprom_data_dict: dict,
    *,
    pulse_us: int = 0,
):
    """Drive a full, otherwise-successful ``write_eprom()`` against a real
    27C chip through a fake serial port, capturing the composed
    ``command_dict`` at the transport boundary
    (``SerialCommunicator.find_and_connect``).

    Mirrors ``tests/test_write_skip_sdp_unlock.py``'s ``_drive_write``,
    but calls ``write_eprom`` DIRECTLY -- no ``CliRunner`` here.

    Returns ``(ok, captured)`` where ``captured[0]`` is the dict
    ``SerialCommunicator.find_and_connect`` received.
    """
    input_file = tmp_path / f"{_REAL_27C_CHIP}.bin"
    input_file.write_bytes(b"\x01\x02\x03\x04")

    for frame in write_success_frames():
        fake_serial.feed(frame)

    operator = EpromOperator(ConfigManager())
    with connect_via(make_comm) as captured:
        ok = operator.write_eprom(
            _REAL_27C_CHIP,
            eprom_data_dict,
            str(input_file),
            pulse_us=pulse_us,
        )
    return ok, captured


def test_override_rides_the_db_dict(tmp_path, make_comm, fake_serial) -> None:
    """``write_eprom(..., pulse_us=1234)`` rides the
    existing ``"pulse-delay"`` wire key -- the composed ``command_dict``
    carries the override value verbatim.
    """
    ok, captured = _drive_write_for_pulse_override(
        tmp_path, make_comm, fake_serial, _w27c512_programmer_dict(), pulse_us=1234
    )
    assert ok is True, "the driven write must complete successfully"
    assert captured[0]["pulse-delay"] == 1234, (
        "pulse_us must override the wire 'pulse-delay' value "
        f"verbatim; got {captured[0].get('pulse-delay')!r}"
    )


def test_override_does_not_mutate_the_caller_dict(
    tmp_path, make_comm, fake_serial
) -> None:
    """The override must rebind a SHALLOW COPY, never mutate the
    caller's dict -- a mutation would silently change every subsequent
    chip in a batch loop that reuses the same programmer dict.
    """
    programmer_dict = _w27c512_programmer_dict()
    snapshot = copy.deepcopy(programmer_dict)

    ok, _captured = _drive_write_for_pulse_override(
        tmp_path, make_comm, fake_serial, programmer_dict, pulse_us=1234
    )
    assert ok is True, "the driven write must complete successfully"

    assert programmer_dict == snapshot, (
        "write_eprom's pulse_us override must not mutate the "
        "caller's dict in place -- a batch loop reusing this dict for a "
        f"later chip would silently inherit the override. Before: "
        f"{snapshot!r}; after: {programmer_dict!r}"
    )
    assert programmer_dict["pulse-delay"] == 100, (
        "the caller's own dict must still carry the database pulse "
        "value (100 us for w27c512), not the override; got "
        f"{programmer_dict.get('pulse-delay')!r}"
    )


def test_no_new_wire_field_is_added(tmp_path, make_comm, fake_serial) -> None:
    """The override adds ZERO new keys to the composed
    ``command_dict`` -- ``"pulse-delay"`` already existed. Drives
    ``write_eprom`` TWICE (with and without the override, on independent
    ``(serial, comm)`` pairs -- a successful write closes its fake serial
    port) and compares the two runs' key sets.
    """
    without_ok, without_captured = _drive_write_for_pulse_override(
        tmp_path, make_comm, fake_serial, _w27c512_programmer_dict(), pulse_us=0
    )
    assert without_ok is True, "the driven write must complete successfully"

    fresh_serial, fresh_comm = fresh_serial_and_comm()
    with_ok, with_captured = _drive_write_for_pulse_override(
        tmp_path, fresh_comm, fresh_serial, _w27c512_programmer_dict(), pulse_us=1234
    )
    assert with_ok is True, "the driven write must complete successfully"

    without_keys = set(without_captured[0])
    with_keys = set(with_captured[0])
    assert with_keys == without_keys, (
        "--pulse-us must add NO new wire key -- the override "
        f"run's key set {with_keys} must equal the no-override run's key "
        f"set {without_keys}"
    )
    assert "pulse-us" not in with_keys and "pulse_us" not in with_keys, (
        "neither the CLI spelling ('pulse-us') nor the Python "
        f"spelling ('pulse_us') may ever become a wire key; got {with_keys}"
    )


def test_absent_flag_leaves_db_pulse(tmp_path, make_comm, fake_serial) -> None:
    """With ``pulse_us`` at its default (``0``, "not supplied"),
    the wire ``"pulse-delay"`` value is exactly the database's own value --
    unchanged.
    """
    programmer_dict = _w27c512_programmer_dict()
    db_pulse_delay = programmer_dict["pulse-delay"]

    ok, captured = _drive_write_for_pulse_override(
        tmp_path, make_comm, fake_serial, programmer_dict, pulse_us=0
    )
    assert ok is True, "the driven write must complete successfully"
    assert captured[0]["pulse-delay"] == db_pulse_delay, (
        "an absent --pulse-us must leave the database pulse-delay "
        f"value ({db_pulse_delay}) unchanged; got "
        f"{captured[0].get('pulse-delay')!r}"
    )


def make_app_context(
    *,
    db: EpromDatabase | Mock | None = None,
    config_manager: ConfigManager | Mock | None = None,
    eprom_operator: EpromOperator | Mock | None = None,
    hardware_manager: HardwareManager | Mock | None = None,
    firmware_manager: FirmwareManager | Mock | None = None,
    eprom_presenter: EpromConsolePresenter | Mock | None = None,
) -> AppContext:
    """Typed local delegate onto ``tests/conftest.py``'s shared factory.

    ``eprom_operator`` defaults to a REAL ``EpromOperator``, not a
    ``Mock``, because ``_drive_write_via_cli`` below proves a value reaches
    the composed wire ``command_dict``, which only a real ``EpromOperator``
    composes.
    """
    if config_manager is None:
        config_manager = ConfigManager()
    if eprom_operator is None:
        eprom_operator = EpromOperator(config_manager)
    return _make_app_context(
        db=db,
        config_manager=config_manager,
        eprom_operator=eprom_operator,
        hardware_manager=hardware_manager,
        firmware_manager=firmware_manager,
        eprom_presenter=eprom_presenter,
    )


def _drive_write_via_cli(
    runner: CliRunner,
    tmp_path,
    make_comm,
    fake_serial,
    extra_args: list | None = None,
):
    """Invoke ``firestarter write <chip> <file> [extra_args]`` end to end
    through ``click.testing.CliRunner``, capturing the composed
    ``command_dict`` at the transport boundary
    (``SerialCommunicator.find_and_connect``).

    Feeds ``write_success_frames()`` and captures through ``connect_via``.
    The captured list stays EMPTY if the write is refused before
    ``find_and_connect`` is ever called -- the oracle for the no-port-opened
    test below.

    Always passes ``obj=app`` (a pre-built ``AppContext``): ``cli()``'s own
    group callback special-cases this (``if ctx.obj is not None and
    isinstance(ctx.obj, AppContext): return``) and returns immediately,
    BEFORE constructing a real ``EpromDatabase``/``HardwareManager``/
    ``FirmwareManager`` -- so even the refusal-path tests below (cases 3, 4
    and 6) stay hardware- and disk-free regardless of which subcommand they
    target.

    Returns ``(result, captured)``.
    """
    input_file = tmp_path / f"{_REAL_27C_CHIP}.bin"
    input_file.write_bytes(b"\x01\x02\x03\x04")

    for frame in write_success_frames():
        fake_serial.feed(frame)

    app = make_app_context()
    args = ["write", _REAL_27C_CHIP, str(input_file), *(extra_args or [])]
    with connect_via(make_comm) as captured:
        result = runner.invoke(cli, args, obj=app)
    return result, captured


def test_override_reaches_the_wire_through_the_cli(
    runner: CliRunner, tmp_path, make_comm, fake_serial
) -> None:
    """The override reaches the wire end to end through the REAL CLI, via
    ``firestarter write <chip> <file> --pulse-us N``.
    """
    result, captured = _drive_write_via_cli(
        runner, tmp_path, make_comm, fake_serial, extra_args=["--pulse-us", "1234"]
    )
    assert result.exit_code == 0, (
        f"expected a successful write; got exit {result.exit_code}, "
        f"output:\n{result.output}"
    )
    assert captured[0]["pulse-delay"] == 1234, (
        "--pulse-us must reach the wire's existing 'pulse-delay' "
        f"key verbatim through the real CLI; got "
        f"{captured[0].get('pulse-delay')!r}"
    )


def test_override_always_reports(
    runner: CliRunner, tmp_path, make_comm, fake_serial, caplog
) -> None:
    """Every ``--pulse-us`` invocation prints a MANDATORY,
    default-visible provenance line -- no ``-v`` needed -- naming BOTH the
    database pulse it replaced and the override that replaced it, plus the
    chip. A log captured without the command line beside it cannot
    otherwise tell you the pulse was not the database's. Each required fact
    has its own assertion, so a wording change that drops one fact fails on
    exactly that fact.
    """
    caplog.set_level(logging.DEBUG)
    result, _captured = _drive_write_via_cli(
        runner, tmp_path, make_comm, fake_serial, extra_args=["--pulse-us", "1234"]
    )
    assert result.exit_code == 0, (
        f"expected a successful write; output:\n{result.output}"
    )
    output = result.output

    assert "W27C512" in output, f"the report line must name the chip; output:\n{output}"
    assert "1234" in output, (
        f"the report line must name the override value (1234); output:\n{output}"
    )
    assert "100" in output, (
        "the report line must name the database pulse it replaced "
        f"(100 us for w27c512); output:\n{output}"
    )
    assert "not the database" in output.lower(), (
        "the report line must state plainly that this run's timing "
        f"is NOT the database's; output:\n{output}"
    )

    assert not any(
        "overrides the database" in r.getMessage().lower() for r in caplog.records
    ), (
        "the report line must not be emitted via the logging module "
        f"at all; unexpected log records: {[r.getMessage() for r in caplog.records]}"
    )


_REFUSAL_EXPECTED_SUBSTRINGS = {
    "0": ["0", "not in the range", "1<=x<=65535"],
    "65536": ["65536", "not in the range", "1<=x<=65535"],
    "abc": ["abc", "not a valid integer range"],
}


def test_out_of_range_is_refused_at_parse_time(
    runner: CliRunner, tmp_path, make_comm, fake_serial
) -> None:
    """An out-of-range or non-integer ``--pulse-us`` is refused at
    CLICK PARSE TIME with exit code 2 -- NOT 1, the app's usual
    ``sys.exit(1)`` failure code. Click's ``IntRange`` refusal is a
    ``click.UsageError``, raised during parameter processing BEFORE
    ``write()``'s body (and therefore before ``@map_typed_errors``, which
    decorates the body and never sees a parse-time exception) ever runs --
    that is why the assertion below is 2, not the app's usual 1.

    Three sub-cases, one test function (each gets its own message so a
    failure names exactly which value regressed): ``0`` and ``65536`` are
    numeric bound violations; ``abc`` fails ``IntRange``'s own integer
    conversion before the bound is ever checked.
    """
    for bad_value in ("0", "65536", "abc"):
        result, _captured = _drive_write_via_cli(
            runner,
            tmp_path,
            make_comm,
            fake_serial,
            extra_args=["--pulse-us", bad_value],
        )
        assert result.exit_code == 2, (
            f"--pulse-us {bad_value!r} must be refused at parse "
            f"time with exit 2 (a click.UsageError), not the app's usual "
            f"exit 1; got {result.exit_code}, output:\n{result.output}"
        )
        for substring in _REFUSAL_EXPECTED_SUBSTRINGS[bad_value]:
            assert substring in result.output, (
                f"refusing --pulse-us {bad_value!r} must mention "
                f"{substring!r} (an actionable message naming the "
                f"offending value and the accepted range); "
                f"output:\n{result.output}"
            )


def test_refusal_opens_no_port(
    runner: CliRunner, tmp_path, make_comm, fake_serial
) -> None:
    """A refused ``--pulse-us`` value must open NO serial port at all --
    ``find_and_connect`` must never be called, so no serial byte is ever
    sent. Same three sub-cases as
    ``test_out_of_range_is_refused_at_parse_time``, one test function.

    ``cli()``'s group callback runs FIRST, before ``write()``'s own
    parameters are type-converted, so ``AppContext`` already exists by the
    time Click refuses ``--pulse-us``. NOTHING in ``cli()`` or
    ``AppContext`` construction opens a port -- port-opening is confined to
    ``SerialCommunicator.find_and_connect``, called only from inside
    ``write_eprom``'s own body, which a parse-time refusal never reaches.
    """
    for bad_value in ("0", "65536", "abc"):
        _result, captured = _drive_write_via_cli(
            runner,
            tmp_path,
            make_comm,
            fake_serial,
            extra_args=["--pulse-us", bad_value],
        )
        assert captured == [], (
            f"--pulse-us {bad_value!r} must be refused before "
            f"find_and_connect is ever called -- no serial byte may be "
            f"sent; got captured={captured!r}"
        )


def test_write_without_pulse_us_still_works(
    runner: CliRunner, tmp_path, make_comm, fake_serial
) -> None:
    """``firestarter write CHIP file.bin`` with NO ``--pulse-us`` must
    still exit 0.
    ``click.IntRange(1, 65535)`` type-casts the option's DEFAULT, not just
    a user-supplied value -- ``default=0`` would be out of range and would
    raise a ``UsageError`` before ``write()``'s body ever runs, breaking
    EVERY ``write`` invocation that supplies no flag at all. The CI smoke
    step (``firestarter --help``) never invokes ``write``, so nothing else
    in this tree catches a ``default=0`` regression -- this test is the
    only thing that does.
    """
    result, captured = _drive_write_via_cli(runner, tmp_path, make_comm, fake_serial)
    assert result.exit_code == 0, (
        f"a bare `write` with no --pulse-us must "
        f"exit 0; got {result.exit_code}, output:\n{result.output}"
    )
    assert captured[0]["pulse-delay"] == 100, (
        "with no --pulse-us, the wire 'pulse-delay' must equal the "
        f"database value (100 us for w27c512); got "
        f"{captured[0].get('pulse-delay')!r}"
    )


def test_flag_is_write_only(runner: CliRunner, tmp_path) -> None:
    """``--pulse-us`` is exposed on ``write`` ONLY -- ``read``,
    ``verify``, ``blank`` and ``erase`` emit no program pulse, so there is
    nothing to override.

    Two proofs: (a) each of the other four commands with ``--pulse-us``
    exits 2 as an unrecognised option -- no serial fixture needed, since
    Click refuses before the handler runs; (b) ``--help`` lists the option
    for ``write`` and for no other of the five commands.
    """
    app = make_app_context()
    other_commands = {
        "read": ["read", _REAL_27C_CHIP],
        "verify": ["verify", _REAL_27C_CHIP, "dummy.bin"],
        "blank": ["blank", _REAL_27C_CHIP],
        "erase": ["erase", _REAL_27C_CHIP],
    }
    for name, base_args in other_commands.items():
        result = runner.invoke(cli, [*base_args, "--pulse-us", "100"], obj=app)
        assert result.exit_code == 2, (
            f"`{name} --pulse-us` must be refused as an unrecognised "
            f"option (exit 2); got {result.exit_code}, "
            f"output:\n{result.output}"
        )
        assert "no such option" in result.output.lower(), (
            f"`{name} --pulse-us` refusal must name the unrecognised "
            f"option; output:\n{result.output}"
        )

    for name in ("write", "read", "verify", "blank", "erase"):
        help_result = runner.invoke(cli, [name, "--help"])
        assert help_result.exit_code == 0, help_result.output
        assert ("--pulse-us" in help_result.output) is (name == "write"), (
            f"only write's --help may list --pulse-us; {name}:\n{help_result.output}"
        )
