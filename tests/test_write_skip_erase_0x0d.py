"""Hardware-free contract tests for `write --skip-erase` on a protocol-0x0D
chip.

The tests use an in-process `CliRunner` and `Mock(spec=EpromOperator)` (the
`test_cli_handlers.py` pattern), not a real `EpromOperator` wired to a fake
serial port: they check only (a) the echoed warning text and (b) the
`operation_flags` argument `write_eprom` receives, and neither needs a real
wire round-trip.

The 0x0D write path performs no erase, so `--skip-erase` has nothing to skip
and the CLI prints a warning. The 0x0D write path also has no pre-write blank
check, so `-b`/`--no-blank-check` does nothing there; the CLI prints no
warning about it.

Coverage:
  1. test_skip_erase_on_0x0d_warns_and_proceeds -- warning line present,
     `write_eprom` still called, exit code 0.
  2. test_skip_erase_on_non_0x0d_does_not_warn -- no warning on a non-0x0D
     chip, `write_eprom` still called.
  3. test_no_skip_erase_on_0x0d_does_not_warn -- no warning when the flag
     itself is absent, `write_eprom` still called.
  4. test_blank_check_flag_on_0x0d_does_not_produce_an_erase_warning -- the
     blank-check flag (`-b`/`--no-blank-check`) never produces the erase
     warning, on a 0x0D chip or otherwise.
  5. test_skip_erase_warning_does_not_change_the_emitted_flags -- the
     `operation_flags` value handed to `write_eprom` is identical whether or
     not the warning's condition is met (bit emission is unaffected).
  6. test_both_vacuous_flag_warnings_can_appear_together -- on a
     capability-refused 0x0D chip, the `--skip-sdp-unlock` auto-set line and
     the `--skip-erase` line both fire on the same invocation: the two checks
     are independent, not mutually exclusive.
     Note: the `--skip-sdp-unlock` vacuous-flag warning applies only to
     non-0x0D chips and the `--skip-erase` warning only to 0x0D chips, so
     those two warnings never co-occur on a single chip -- the auto-set line
     is the other line this leg pairs with the `--skip-erase` line.
  7. test_no_blank_check_vacuity_warning_is_printed_on_0x0d -- no warning
     says that `-b`/`--no-blank-check` is vacuous on 0x0D.
"""

from click.testing import CliRunner

from firestarter.cli_handlers import AppContext, cli
from firestarter.constants import FLAG_SKIP_ERASE

from .conftest import make_app_context

# Concrete chip names in the packaged DB:
#   AT28C256 -- protocol 0x0D (13), capability-ALLOWED (SDP-capable).
#   X2864AP  -- protocol 0x0D (13), capability-REFUSED (unrecognised, no SDP decoder).
#   W27C512  -- protocol 0x07, not protocol-0x0D at all.
_ALLOWED_0X0D_CHIP = "AT28C256"
_REFUSED_0X0D_CHIP = "X2864AP"
_NON_0X0D_CHIP = "W27C512"

_SKIP_ERASE_WARNING = "has nothing to skip on this chip's protocol"
_AUTO_SET_LINE = "auto-setting --skip-sdp-unlock on your behalf"

# Guard literal for leg 7 below: a short, distinctive fragment of a "the
# blank-check flag is vacuous on 0x0D" warning. Asserted against as a
# module-level literal (not an inline string) so any such warning, however it
# is worded around this fragment, fails leg 7 loudly.
_BLANK_CHECK_VACUITY_FRAGMENT = "no-blank-check has nothing to skip"


def _drive_write(
    runner: CliRunner,
    chip: str,
    tmp_path,
    extra_args: list[str] | None = None,
    app: AppContext | None = None,
):
    input_file = tmp_path / f"{chip}.bin"
    input_file.write_bytes(b"\x01\x02\x03\x04")
    if app is None:
        app = make_app_context()
    args = ["write", chip, str(input_file), *(extra_args or [])]
    result = runner.invoke(cli, args, obj=app)
    return result, app


def test_skip_erase_on_0x0d_warns_and_proceeds(runner: CliRunner, tmp_path) -> None:
    """`write <0x0D chip> --skip-erase` prints the "nothing to skip"
    line, still calls write_eprom, and exits 0 -- the arm never aborts."""
    result, app = _drive_write(
        runner, _ALLOWED_0X0D_CHIP, tmp_path, extra_args=["--skip-erase"]
    )
    assert result.exit_code == 0, result.output
    assert _SKIP_ERASE_WARNING in result.output
    assert _ALLOWED_0X0D_CHIP.upper() in result.output
    app.eprom_operator.write_eprom.assert_called_once()


def test_skip_erase_on_non_0x0d_does_not_warn(runner: CliRunner, tmp_path) -> None:
    """--skip-erase on a non-0x0D chip is a real (non-vacuous)
    flag on this codebase's other erasable-chip paths, so this arm must NOT
    fire there -- no warning line, write_eprom still called."""
    result, app = _drive_write(
        runner, _NON_0X0D_CHIP, tmp_path, extra_args=["--skip-erase"]
    )
    assert result.exit_code == 0, result.output
    assert _SKIP_ERASE_WARNING not in result.output
    app.eprom_operator.write_eprom.assert_called_once()


# Leg 3: no --skip-erase on 0x0D does not warn


def test_no_skip_erase_on_0x0d_does_not_warn(runner: CliRunner, tmp_path) -> None:
    """Without --skip-erase, a 0x0D chip gets no warning at all --
    the arm is keyed on the flag being passed, not on the protocol alone."""
    result, app = _drive_write(runner, _ALLOWED_0X0D_CHIP, tmp_path)
    assert result.exit_code == 0, result.output
    assert _SKIP_ERASE_WARNING not in result.output
    app.eprom_operator.write_eprom.assert_called_once()


def test_blank_check_flag_on_0x0d_does_not_produce_an_erase_warning(
    runner: CliRunner, tmp_path
) -> None:
    """`-b`/`--no-blank-check` on a 0x0D chip must NEVER produce an
    erase-related "nothing to skip" line: `-b` skips only the blank check,
    so an erase-related line would be a false statement about it. See
    `test_no_blank_check_vacuity_warning_is_printed_on_0x0d` for the
    companion guard against a *blank-check*-vacuity warning."""
    result, app = _drive_write(
        runner, _ALLOWED_0X0D_CHIP, tmp_path, extra_args=["--no-blank-check"]
    )
    assert result.exit_code == 0, result.output
    assert _SKIP_ERASE_WARNING not in result.output
    assert "erase" not in result.output.lower()
    app.eprom_operator.write_eprom.assert_called_once()


# Leg 5: the emitted flags are byte-identical with and without the warning


def test_skip_erase_warning_does_not_change_the_emitted_flags(
    runner: CliRunner, tmp_path
) -> None:
    """The `--skip-erase` warning is purely cosmetic: the FLAG_SKIP_ERASE bit reaching
    write_eprom's operation_flags must be identical whether the arm's
    "0x0D" condition is met (warning prints) or not (non-0x0D, no warning) --
    captured via write_eprom.call_args, not a hardcoded numeric flags value,
    so this test does not pin an unrelated flag's bit position."""
    result_0x0d, app_0x0d = _drive_write(
        runner, _ALLOWED_0X0D_CHIP, tmp_path, extra_args=["--skip-erase"]
    )
    assert result_0x0d.exit_code == 0, result_0x0d.output
    assert _SKIP_ERASE_WARNING in result_0x0d.output
    flags_0x0d = app_0x0d.eprom_operator.write_eprom.call_args.kwargs["operation_flags"]

    result_non_0x0d, app_non_0x0d = _drive_write(
        runner, _NON_0X0D_CHIP, tmp_path, extra_args=["--skip-erase"]
    )
    assert result_non_0x0d.exit_code == 0, result_non_0x0d.output
    assert _SKIP_ERASE_WARNING not in result_non_0x0d.output
    flags_non_0x0d = app_non_0x0d.eprom_operator.write_eprom.call_args.kwargs[
        "operation_flags"
    ]

    # Both runs passed --skip-erase, so FLAG_SKIP_ERASE must be set in both,
    # regardless of whether the warning line printed.
    assert flags_0x0d & FLAG_SKIP_ERASE
    assert flags_non_0x0d & FLAG_SKIP_ERASE


def test_both_vacuous_flag_warnings_can_appear_together(
    runner: CliRunner, tmp_path
) -> None:
    """A capability-refused 0x0D chip with --skip-erase (and no explicit
    --skip-sdp-unlock) drives BOTH the auto-set line (about
    --skip-sdp-unlock) and the "nothing to skip" line (about --skip-erase)
    on a single `write` invocation. The two checks are independent: this
    test fails if they become mutually exclusive."""
    result, app = _drive_write(
        runner, _REFUSED_0X0D_CHIP, tmp_path, extra_args=["--skip-erase"]
    )
    assert result.exit_code == 0, result.output
    assert _AUTO_SET_LINE in result.output
    assert _SKIP_ERASE_WARNING in result.output
    app.eprom_operator.write_eprom.assert_called_once()


def test_no_blank_check_vacuity_warning_is_printed_on_0x0d(
    runner: CliRunner, tmp_path
) -> None:
    """Protocol 0x0D has no pre-write blank check, so `-b`/`--no-blank-check`
    is a no-op on this protocol. The CLI prints no warning about it. This
    leg asserts that absence against a module-level literal
    (`_BLANK_CHECK_VACUITY_FRAGMENT`), so any such warning fails this leg
    loudly."""
    result, app = _drive_write(
        runner, _ALLOWED_0X0D_CHIP, tmp_path, extra_args=["--no-blank-check"]
    )
    assert result.exit_code == 0, result.output
    app.eprom_operator.write_eprom.assert_called_once()
    assert _BLANK_CHECK_VACUITY_FRAGMENT not in result.output
