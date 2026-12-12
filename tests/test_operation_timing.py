"""Operations report elapsed time, and a speed for the data-transfer ones."""

from __future__ import annotations

import re
from unittest.mock import Mock

from click.testing import CliRunner

from firestarter.cli_handlers import cli
from firestarter.eprom_operations import EpromOperator, format_timing

from .conftest import make_app_context, write_success_frames
from .test_write_verify import _drive_write


def test_format_timing_with_bytes_adds_speed() -> None:
    assert format_timing(2.0, 2048) == "2.00s, 1.0 KiB/s"


def test_format_timing_without_bytes_has_no_speed() -> None:
    assert format_timing(1.5) == "1.50s"
    assert format_timing(1.5, 0) == "1.50s"


def test_format_timing_zero_seconds_has_no_speed() -> None:
    assert format_timing(0.0, 1024) == "0.00s"


def test_write_success_line_has_elapsed_and_speed(tmp_path, caplog) -> None:
    with caplog.at_level("INFO", logger="EpromOperator"):
        ok, operator = _drive_write(tmp_path, frames=write_success_frames())
    assert ok is True
    line = next(
        r.message for r in caplog.records if r.message.startswith("Write to AT28C256")
    )
    assert re.search(r"successful \(\d+\.\d\ds(, [\d.]+ KiB/s)?\)", line)
    assert operator.last_write_timing is not None


def test_write_timing_recorded_even_when_verdict_suppressed(tmp_path) -> None:
    ok, operator = _drive_write(
        tmp_path, frames=write_success_frames(), suppress_verdict_line=True
    )
    assert ok is True
    assert operator.last_write_timing is not None


def _run_write_verify(verdict: int):
    operator = Mock(spec=EpromOperator)
    operator.write_eprom.return_value = True
    operator.verify_eprom.return_value = verdict
    operator.last_write_timing = "1.20s, 45.3 KiB/s"
    operator.last_verify_timing = "0.88s, 60.0 KiB/s"
    app = make_app_context(eprom_operator=operator)
    return CliRunner().invoke(cli, ["write", "W27C512", "in.bin", "--verify"], obj=app)


def test_write_verify_verdict_carries_write_and_verify_timing() -> None:
    result = _run_write_verify(0)
    assert result.exit_code == 0
    assert "(write 1.20s, 45.3 KiB/s; verify 0.88s, 60.0 KiB/s)" in result.output


def test_write_verify_mismatch_verdict_carries_timing() -> None:
    result = _run_write_verify(1)
    assert result.exit_code == 1
    assert "(write 1.20s, 45.3 KiB/s; verify 0.88s, 60.0 KiB/s)" in result.output
