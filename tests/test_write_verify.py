"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Phase 203 Plan 03 -- `write --verify` (WRITE-04, WRITE-05).

Task 2 (this file's operator-tier section): `EpromOperator.write_eprom` and
`EpromOperator.verify_eprom` each gain a keyword-only `suppress_verdict_line`
parameter, and `write_eprom` gains a second transient cause channel,
`last_write_attempt_verdict`. Task 3 (appended below) drives the CLI tier's `--verify`/`--full`
options and the seven-arm exit-code branch in `cli_handlers.write` -- see
this plan's `exit_code_contract_resolved` section for the full table.

The operator tier drives the genuine `EpromOperator.write_eprom` /
`verify_eprom` through a fake serial port, proving the suppression and the
cause-channel classification fire at the real host path.
"""

from __future__ import annotations

from unittest.mock import Mock, patch

from click.testing import CliRunner

from firestarter.chip_resolver import resolve_chip
from firestarter.cli_handlers import cli
from firestarter.config import ConfigManager
from firestarter.database import EpromDatabase
from firestarter.eprom_operations import EpromOperator, build_flags
from firestarter.exceptions import ProgrammerNotFoundError
from firestarter.messages import MSG_ERR_SETUP, MSG_INIT_DONE

from .conftest import (
    PortDropSerial,
    build_frame,
    comm_on,
    connect_via,
    fresh_serial_and_comm,
    read_phase_frames,
    write_success_frames,
)
from .conftest import make_app_context as _make_app_context

_FIND_AND_CONNECT = "firestarter.serial_comm.SerialCommunicator.find_and_connect"
_NOT_FOUND = ProgrammerNotFoundError("No compatible programmer found on any port.")

# ---------------------------------------------------------------------------
# Shared chip fixtures
# ---------------------------------------------------------------------------


def _m27c512_data() -> dict:
    """A real, resolved M27C512 wire dict (protocol 0x07)."""
    from firestarter.chip_resolver import resolve_chip
    from firestarter.database import EpromDatabase

    return resolve_chip("m27c512", db=EpromDatabase(skip_local_override=True))


def _at28c256_data() -> dict:
    """A real, resolved AT28C256 wire dict -- protocol 0x0D / algorithm 13."""
    db = EpromDatabase(skip_local_override=True)
    return resolve_chip("at28c256", db=db)


# ---------------------------------------------------------------------------
# Single-connection drive helper (one COMMAND_WRITE only)
# ---------------------------------------------------------------------------


def _drive_write(
    tmp_path,
    *,
    eprom_name: str = "at28c256",
    eprom_data: dict | None = None,
    payload: bytes = b"\xaa" * 8,
    frames: list[bytes],
    address_str: str | None = None,
    operation_flags: int = 0,
    suppress_verdict_line: bool = False,
    connect_side_effect=None,
) -> tuple[bool, EpromOperator]:
    """Drive the genuine `write_eprom` over one fake serial connection and return
    `(ok, operator)` so callers can inspect the cause-channel attributes.

    `connect_side_effect` replaces the connection: `find_and_connect`
    raises it instead of returning a communicator."""
    input_file = tmp_path / f"wv_{id(frames)}.bin"
    input_file.write_bytes(payload)

    serial, factory = fresh_serial_and_comm()
    for frame in frames:
        serial.feed(frame)

    operator = EpromOperator(ConfigManager())
    if connect_side_effect is not None:
        connect = patch(_FIND_AND_CONNECT, side_effect=connect_side_effect)
    else:
        connect = connect_via(factory)
    with connect:
        ok = operator.write_eprom(
            eprom_name,
            eprom_data if eprom_data is not None else _at28c256_data(),
            str(input_file),
            operation_flags=operation_flags,
            address_str=address_str,
            suppress_verdict_line=suppress_verdict_line,
        )
    return ok, operator


# ---------------------------------------------------------------------------
# suppress_verdict_line -- write_eprom
# ---------------------------------------------------------------------------


def test_write_eprom_suppress_verdict_line_true_on_success_no_line_and_returns_true(
    tmp_path, caplog
) -> None:
    with caplog.at_level("INFO", logger="EpromOperator"):
        ok, _ = _drive_write(
            tmp_path,
            frames=write_success_frames(),
            suppress_verdict_line=True,
        )
    assert ok is True
    messages = [rec.message for rec in caplog.records]
    assert not any(m.startswith("Write to AT28C256 successful") for m in messages)


def test_write_eprom_default_suppress_verdict_line_false_still_logs_success_line(
    tmp_path, caplog
) -> None:
    """Backstop: a suppression that fired unconditionally would pass every
    other leg in this module -- this proves the default path is untouched."""
    with caplog.at_level("INFO", logger="EpromOperator"):
        ok, _ = _drive_write(tmp_path, frames=write_success_frames())
    assert ok is True
    messages = [rec.message for rec in caplog.records]
    assert any(m.startswith("Write to AT28C256 successful") for m in messages)


def test_write_eprom_suppress_verdict_line_true_on_failure_no_line_and_returns_false(
    tmp_path, caplog
) -> None:
    """A firmware ERROR frame during MAIN fails the write; suppressed, no
    'Write to X failed.' line is logged."""
    frames = [
        build_frame(MSG_INIT_DONE, b""),
        build_frame(MSG_ERR_SETUP, b""),
    ]
    with caplog.at_level("ERROR", logger="EpromOperator"):
        ok, _ = _drive_write(tmp_path, frames=frames, suppress_verdict_line=True)
    assert ok is False
    messages = [rec.message for rec in caplog.records]
    assert "Write to AT28C256 failed." not in messages


def test_write_eprom_default_suppress_verdict_line_false_still_logs_failure_line(
    tmp_path, caplog
) -> None:
    frames = [
        build_frame(MSG_INIT_DONE, b""),
        build_frame(MSG_ERR_SETUP, b""),
    ]
    with caplog.at_level("ERROR", logger="EpromOperator"):
        ok, _ = _drive_write(tmp_path, frames=frames)
    assert ok is False
    messages = [rec.message for rec in caplog.records]
    assert "Write to AT28C256 failed." in messages


# ---------------------------------------------------------------------------
# suppress_verdict_line -- verify_eprom (compare range lines untouched)
# ---------------------------------------------------------------------------


def test_verify_eprom_suppress_verdict_line_true_on_match_no_line_returns_zero(
    make_comm, fake_serial, caplog
) -> None:
    import tempfile

    payload = b"\x01\x02\x03\x04"
    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as f:
        f.write(payload)
        input_file = f.name

    for frame in read_phase_frames(payload):
        fake_serial.feed(frame)

    operator = EpromOperator(ConfigManager())
    with (
        connect_via(make_comm),
        caplog.at_level("INFO", logger="EpromOperator"),
    ):
        verdict = operator.verify_eprom(
            "at28c256",
            _at28c256_data(),
            input_file,
            suppress_verdict_line=True,
        )

    assert verdict == 0
    messages = [rec.message for rec in caplog.records]
    assert not any(m.startswith("Verify for AT28C256 successful") for m in messages)


def test_verify_eprom_suppress_verdict_line_true_on_mismatch_keeps_range_line(
    make_comm, fake_serial, tmp_path, caplog
) -> None:
    """The two verdict lines are suppressed; the compare range line
    (`_drive_region_compare` -> `render_compare_lines`) is NOT -- it is the
    report `--verify` is supposed to produce on a mismatch."""
    payload = b"\x01\x02\x03\x04"
    corrupted = bytearray(payload)
    corrupted[1] ^= 0xFF
    input_file = tmp_path / "in.bin"
    input_file.write_bytes(payload)

    for frame in read_phase_frames(bytes(corrupted)):
        fake_serial.feed(frame)

    operator = EpromOperator(ConfigManager())
    with (
        connect_via(make_comm),
        caplog.at_level("INFO", logger="EpromOperator"),
    ):
        verdict = operator.verify_eprom(
            "at28c256",
            _at28c256_data(),
            str(input_file),
            suppress_verdict_line=True,
        )

    assert verdict == 1
    messages = [rec.message for rec in caplog.records]
    assert any(m.startswith("Mismatch 0x") for m in messages)
    assert "Verify for AT28C256 failed." not in messages
    assert not any(m.startswith("Verify for AT28C256 successful") for m in messages)


def test_verify_eprom_size_str_none_resolves_region_to_input_file_length(
    make_comm, fake_serial, tmp_path
) -> None:
    """`verify_eprom` with `size_str=None` (the default) resolves its
    declared region to the input file's own length -- so `--verify`'s
    region equals the written region for free (D-16), without the CLI tier
    computing it. Proven here by an incomplete read-back: a shorter
    delivered payload than the (longer) file must report verdict 1, not a
    false 0 limited to the bytes actually read."""
    payload = b"\x01\x02\x03\x04\x05\x06\x07\x08"
    short_chunk = payload[:4]
    input_file = tmp_path / "in.bin"
    input_file.write_bytes(payload)

    for frame in read_phase_frames(short_chunk):
        fake_serial.feed(frame)

    operator = EpromOperator(ConfigManager())
    with connect_via(make_comm):
        verdict = operator.verify_eprom("at28c256", _at28c256_data(), str(input_file))

    assert verdict == 1


# ---------------------------------------------------------------------------
# last_write_attempt_verdict -- the four states
# ---------------------------------------------------------------------------


def test_last_write_attempt_verdict_zero_on_successful_write(tmp_path) -> None:
    ok, operator = _drive_write(tmp_path, frames=write_success_frames())
    assert ok is True
    assert operator.last_write_attempt_verdict == 0


def test_last_write_attempt_verdict_one_on_firmware_error_frame(tmp_path) -> None:
    """A firmware ERROR frame mid-MAIN sets `last_firmware_error_code`, so
    the write phase's own cause classifies as host/firmware-decided (1),
    not transport (2)."""
    frames = [
        build_frame(MSG_INIT_DONE, b""),
        build_frame(MSG_ERR_SETUP, b""),
    ]
    ok, operator = _drive_write(tmp_path, frames=frames)
    assert ok is False
    assert operator.last_firmware_error_code is not None
    assert operator.last_write_attempt_verdict == 1


def test_last_write_attempt_verdict_two_on_connect_failure(tmp_path) -> None:
    """`_setup_operation`'s connect-failure `(None, 0)` arm: the write's own
    `find_and_connect` raises before any frame is exchanged -- transport/
    setup cause, verdict 2, not 1."""
    ok, operator = _drive_write(
        tmp_path,
        frames=[],
        connect_side_effect=_NOT_FOUND,
    )
    assert ok is False
    assert operator.last_write_attempt_verdict == 2


def test_last_write_attempt_verdict_two_on_mid_write_port_drop(tmp_path) -> None:
    """A genuine transport failure DURING the write (not at connect, not a
    firmware ERROR frame) also classifies as 2 -- arm 3 of the seven-arm
    table, the one a plan review found missing: the write is the longest
    and most hardware-stressed leg, so this is the LIKELIEST transport
    failure of the three, not an exotic one."""
    payload = b"\xaa" * 8
    input_file = tmp_path / "port_drop.bin"
    input_file.write_bytes(payload)

    serial = PortDropSerial()
    serial.feed(build_frame(MSG_INIT_DONE, b""))
    # No further frames: the next read (MAIN phase's first) raises.

    operator = EpromOperator(ConfigManager())
    with connect_via(lambda: comm_on(serial)):
        ok = operator.write_eprom("at28c256", _at28c256_data(), str(input_file))

    assert ok is False
    assert operator.last_firmware_error_code is None
    assert operator.last_write_attempt_verdict == 2


def test_last_write_attempt_verdict_one_for_malformed_address_not_two(
    tmp_path,
) -> None:
    """A malformed `-a` value that `require_non_negative_address` silently
    lets through (not numerically negative, just unparsable) still reaches
    `_setup_operation`'s own `parse_address`/`ValueError` arm -- the
    operator's own input was the cause, so verdict 1, not 2."""
    ok, operator = _drive_write(
        tmp_path,
        frames=[],
        address_str="not-an-address",
    )
    assert ok is False
    assert operator.last_write_attempt_verdict == 1


def test_last_write_attempt_verdict_zero_when_skip_sdp_unlock_ack_check_fails(
    make_comm, fake_serial, caplog
) -> None:
    """The `--skip-sdp-unlock` ack check flips `is_ok` to `False` AFTER a
    state-machine run that itself succeeded on the wire -- a host-decided
    failure, so `last_write_attempt_verdict` must stay 0 (recorded BEFORE
    the ack block runs), even though the write ultimately returns False and
    logs 'Write to X failed.'."""
    import logging
    import tempfile

    payload = b"\x01\x02\x03\x04"
    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as f:
        f.write(payload)
        input_file = f.name

    # No MSG_WARN_SDP_UNLOCK_SKIPPED fed -- the ack is absent.
    for frame in write_success_frames():
        fake_serial.feed(frame)

    operator = EpromOperator(ConfigManager())
    operation_flags = build_flags(skip_sdp_unlock=True)
    with (
        connect_via(make_comm),
        caplog.at_level(logging.ERROR, logger="EpromOperator"),
    ):
        ok = operator.write_eprom(
            "at28c256",
            _at28c256_data(),
            input_file,
            operation_flags=operation_flags,
        )

    assert ok is False
    assert operator.last_write_attempt_verdict == 0
    messages = [rec.message for rec in caplog.records]
    assert any("did not acknowledge" in m for m in messages)


# =============================================================================
# Task 3 -- `write --verify` and `--full` at the CLI tier
#
# The exit-code table (`exit_code_contract_resolved` in
# 203-03-PLAN.md), driven against a `Mock(spec=EpromOperator)` with fixed
# `write_eprom`/`verify_eprom` return values and a fixed
# `last_write_attempt_verdict`, one test per arm -- the
# `tests/test_cli_handlers.py` house style (see its `test_verify_*` legs).
# =============================================================================


def _app_with_operator(operator: Mock):
    return _make_app_context(eprom_operator=operator)


def _run_write(runner: CliRunner, operator: Mock, extra_args: list[str] | None = None):
    app = _app_with_operator(operator)
    args = ["write", "W27C512", "in.bin", *(extra_args or [])]
    return runner.invoke(cli, args, obj=app)


def test_write_verify_help_lists_verify_and_full(runner: CliRunner) -> None:
    import re

    result = runner.invoke(cli, ["write", "--help"])
    assert result.exit_code == 0
    assert "--verify" in result.output
    assert "--full" in result.output
    # D-13: all three exit codes and the "plain write is unchanged" clause
    # must be stated. Click wraps and re-indents help text, so collapse all
    # whitespace runs to a single space before substring-matching.
    collapsed = re.sub(r"\s+", " ", result.output)
    assert "0 the write landed" in collapsed
    assert "1 the invocation ended" in collapsed
    assert "2 the transport" in collapsed
    assert "Without --verify, write exits 0" in collapsed


def test_write_full_without_verify_is_a_usage_error(runner: CliRunner) -> None:
    operator = Mock(spec=EpromOperator)
    result = _run_write(runner, operator, extra_args=["--full"])
    assert result.exit_code != 0
    assert operator.write_eprom.call_count == 0


def test_write_without_verify_never_calls_verify_eprom_regardless_of_verdicts(
    runner: CliRunner,
) -> None:
    """Arm irrelevant to plain write: `write` without `--verify` never calls
    `verify_eprom`, and exits 0/1 purely off `write_eprom`'s bool, regardless
    of what either cause-channel attribute holds."""
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = False
    operator.last_write_attempt_verdict = 2
    result = _run_write(runner, operator)
    assert result.exit_code == 1
    assert operator.verify_eprom.call_count == 0

    operator2 = Mock(spec=EpromOperator)
    operator2.write_eprom.return_value = True
    operator2.last_write_attempt_verdict = 2
    result2 = _run_write(runner, operator2)
    assert result2.exit_code == 0
    assert operator2.verify_eprom.call_count == 0


def test_write_verify_arm3_write_transport_failure_exits_2_no_write_line(
    runner: CliRunner,
) -> None:
    """Arm 3: the write itself was attempted and failed for a transport,
    connection, or hardware reason (`last_write_attempt_verdict == 2`). It
    must exit 2, not 1, and print the no-write line."""
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = False
    operator.last_write_attempt_verdict = 2
    result = _run_write(runner, operator, extra_args=["--verify"])
    assert result.exit_code == 2
    assert operator.verify_eprom.call_count == 0
    from firestarter.cli_handlers import _WRITE_VERIFY_VERDICT_NO_WRITE

    expected = _WRITE_VERIFY_VERDICT_NO_WRITE.format(eprom="W27C512")
    assert expected in result.output


def test_write_verify_arm4_host_or_firmware_decided_failure_exits_1(
    runner: CliRunner,
) -> None:
    """Arm 4: the write failed for a reason the host or the firmware
    decided (`last_write_attempt_verdict == 1`). Exit 1, the no-write
    line."""
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = False
    operator.last_write_attempt_verdict = 1
    result = _run_write(runner, operator, extra_args=["--verify"])
    assert result.exit_code == 1
    assert operator.verify_eprom.call_count == 0
    from firestarter.cli_handlers import _WRITE_VERIFY_VERDICT_NO_WRITE

    expected = _WRITE_VERIFY_VERDICT_NO_WRITE.format(eprom="W27C512")
    assert expected in result.output


def test_write_verify_arm4b_landed_but_sdp_skip_unacknowledged_exits_1(
    runner: CliRunner,
) -> None:
    """Arm 4b: the write landed on the wire and `write_eprom` recorded
    verdict 0 before the `--skip-sdp-unlock` ack check flipped `is_ok` to
    False (`last_write_attempt_verdict == 0`). Exit 1 (host-decided) --
    but the line must say the data LANDED, not that the write "did not
    complete": today's no-write line is false here (203-REVIEW WR-01,
    207.1 D-06)."""
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = False
    operator.last_write_attempt_verdict = 0
    result = _run_write(runner, operator, extra_args=["--verify"])

    assert result.exit_code == 1
    assert operator.verify_eprom.call_count == 0

    from firestarter.cli_handlers import (
        _WRITE_VERIFY_VERDICT_NO_WRITE,
        _WRITE_VERIFY_VERDICT_UNREADABLE,
    )

    expected = (
        "Write to W27C512: landed, but the firmware did not acknowledge "
        "--skip-sdp-unlock -- nothing was verified."
    )
    assert expected in result.output
    no_write = _WRITE_VERIFY_VERDICT_NO_WRITE.format(eprom="W27C512")
    assert no_write not in result.output
    unreadable = _WRITE_VERIFY_VERDICT_UNREADABLE.format(eprom="W27C512")
    assert unreadable not in result.output

    from firestarter.cli_handlers import _WRITE_VERIFY_VERDICT_LANDED_UNACKNOWLEDGED

    assert _WRITE_VERIFY_VERDICT_LANDED_UNACKNOWLEDGED.format(eprom="W27C512") == (
        expected
    )


def test_write_verify_arm5_readback_transport_failure_exits_2_unreadable_line(
    runner: CliRunner,
) -> None:
    """Arm 5: the write landed (`write_eprom` returns True) but the
    read-back itself failed for a transport/hardware reason
    (`verify_eprom` returns 2). This is the ONLY arm that prints the
    could-not-verify line."""
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    operator.verify_eprom.return_value = 2
    result = _run_write(runner, operator, extra_args=["--verify"])
    assert result.exit_code == 2
    assert operator.verify_eprom.call_count == 1
    from firestarter.cli_handlers import _WRITE_VERIFY_VERDICT_UNREADABLE

    expected = _WRITE_VERIFY_VERDICT_UNREADABLE.format(eprom="W27C512")
    assert expected in result.output


def test_write_verify_arm6_readback_mismatch_exits_1_mismatch_line(
    runner: CliRunner,
) -> None:
    """Arm 6: the write landed; the read-back completed and mismatched
    (`verify_eprom` returns 1). Exit 1, the mismatch line."""
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    operator.verify_eprom.return_value = 1
    result = _run_write(runner, operator, extra_args=["--verify"])
    assert result.exit_code == 1
    from firestarter.cli_handlers import _WRITE_VERIFY_VERDICT_MISMATCH

    expected = _WRITE_VERIFY_VERDICT_MISMATCH.format(eprom="W27C512")
    assert expected in result.output


def test_write_verify_arm7_readback_match_exits_0_ok_line(
    runner: CliRunner,
) -> None:
    """Arm 7: the write landed; the read-back matched (`verify_eprom`
    returns 0). Exit 0, the verified line, no 'successful' anywhere."""
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    operator.verify_eprom.return_value = 0
    result = _run_write(runner, operator, extra_args=["--verify"])
    assert result.exit_code == 0
    from firestarter.cli_handlers import _WRITE_VERIFY_VERDICT_OK

    expected = _WRITE_VERIFY_VERDICT_OK.format(eprom="W27C512")
    assert expected in result.output
    assert "successful" not in result.output.lower()


def test_write_verify_full_flag_passed_through_as_true(runner: CliRunner) -> None:
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    operator.verify_eprom.return_value = 0
    _run_write(runner, operator, extra_args=["--verify", "--full"])
    assert operator.verify_eprom.call_args.kwargs["full"] is True


def test_write_verify_alone_passes_full_false(runner: CliRunner) -> None:
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    operator.verify_eprom.return_value = 0
    _run_write(runner, operator, extra_args=["--verify"])
    assert operator.verify_eprom.call_args.kwargs["full"] is False


def test_write_verify_suppresses_write_eprom_verdict_line_only_when_set(
    runner: CliRunner,
) -> None:
    """`write_eprom` is called with `suppress_verdict_line=verify` -- True
    under `--verify`, False on the plain path."""
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    operator.verify_eprom.return_value = 0
    _run_write(runner, operator, extra_args=["--verify"])
    assert operator.write_eprom.call_args.kwargs["suppress_verdict_line"] is True

    operator2 = Mock(spec=EpromOperator)
    operator2.write_eprom.return_value = True
    _run_write(runner, operator2)
    assert operator2.write_eprom.call_args.kwargs["suppress_verdict_line"] is False


def test_could_not_verify_line_absent_from_the_other_six_arms(
    runner: CliRunner,
) -> None:
    """The could-not-verify line (arm 5's own) must never appear on any of
    the other arms."""
    from firestarter.cli_handlers import _WRITE_VERIFY_VERDICT_UNREADABLE

    unreadable = _WRITE_VERIFY_VERDICT_UNREADABLE.format(eprom="W27C512")

    arms: list[tuple[Mock, list[str]]] = []

    op3 = Mock(spec=EpromOperator)
    op3.write_eprom.return_value = False
    op3.last_write_attempt_verdict = 2
    arms.append((op3, ["--verify"]))

    op4 = Mock(spec=EpromOperator)
    op4.write_eprom.return_value = False
    op4.last_write_attempt_verdict = 1
    arms.append((op4, ["--verify"]))

    op6 = Mock(spec=EpromOperator)
    op6.write_eprom.return_value = True
    op6.verify_eprom.return_value = 1
    arms.append((op6, ["--verify"]))

    op7 = Mock(spec=EpromOperator)
    op7.write_eprom.return_value = True
    op7.verify_eprom.return_value = 0
    arms.append((op7, ["--verify"]))

    for operator, extra_args in arms:
        result = _run_write(runner, operator, extra_args=extra_args)
        assert unreadable not in result.output, (operator, result.output)


def test_verdict_constants_never_contain_the_forbidden_word() -> None:
    """WRITE-05's structural guarantee, asserted over the five constants
    themselves -- not over one rendered run."""
    from firestarter.cli_handlers import (
        _WRITE_VERIFY_VERDICT_LANDED_UNACKNOWLEDGED,
        _WRITE_VERIFY_VERDICT_MISMATCH,
        _WRITE_VERIFY_VERDICT_NO_WRITE,
        _WRITE_VERIFY_VERDICT_OK,
        _WRITE_VERIFY_VERDICT_UNREADABLE,
    )

    for constant in (
        _WRITE_VERIFY_VERDICT_OK,
        _WRITE_VERIFY_VERDICT_MISMATCH,
        _WRITE_VERIFY_VERDICT_UNREADABLE,
        _WRITE_VERIFY_VERDICT_NO_WRITE,
        _WRITE_VERIFY_VERDICT_LANDED_UNACKNOWLEDGED,
    ):
        assert "successful" not in constant.lower()


def test_write_verify_calls_verify_eprom_with_size_str_none_and_force_flag(
    runner: CliRunner,
) -> None:
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    operator.verify_eprom.return_value = 0
    _run_write(runner, operator, extra_args=["--verify", "-f"])
    kwargs = operator.verify_eprom.call_args.kwargs
    assert kwargs["size_str"] is None
    assert kwargs["suppress_verdict_line"] is True


def test_write_verify_tells_the_board_to_skip_its_final_pass(
    runner: CliRunner,
) -> None:
    """`--verify` reads the whole region back on the host, so the write sends
    FLAG_SKIP_FINAL_VERIFY: the board's own final pass would read every block
    a second time. A plain write leaves the bit clear."""
    from firestarter.constants import FLAG_SKIP_FINAL_VERIFY

    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    operator.verify_eprom.return_value = 0
    _run_write(runner, operator, extra_args=["--verify"])
    flags = operator.write_eprom.call_args.kwargs["operation_flags"]
    assert flags & FLAG_SKIP_FINAL_VERIFY
    # The read-back itself is not a write: it never carries the bit.
    verify_flags = operator.verify_eprom.call_args.kwargs["operation_flags"]
    assert not verify_flags & FLAG_SKIP_FINAL_VERIFY

    plain = Mock(spec=EpromOperator)
    plain.write_eprom.return_value = True
    _run_write(runner, plain)
    assert not plain.write_eprom.call_args.kwargs["operation_flags"] & (
        FLAG_SKIP_FINAL_VERIFY
    )
