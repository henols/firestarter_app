"""Verbose mode diagnostics: environment log and avrdude -v / output logging."""

import logging
import sys
from unittest.mock import MagicMock

import pytest

from firestarter import avr_tool, cli_handlers, firmware
from firestarter.avr_tool import Avrdude
from firestarter.firmware import FirmwareManager


def _avrdude(verbose):
    a = object.__new__(Avrdude)
    a.partno = "atmega328p"
    a.programmer_id = "arduino"
    a.baud_rate = 115200
    a.port = "/dev/ttyUSB0"
    a.command = "avrdude"
    a.config = None
    a.verbose = verbose
    return a


@pytest.mark.parametrize("verbose", [True, False])
def test_dash_v_only_when_verbose(verbose):
    assert ("-v" in _avrdude(verbose).build_options()) is verbose


@pytest.mark.parametrize("verbose", [True, False])
def test_avrdude_output_logged_only_when_verbose(monkeypatch, caplog, verbose):
    proc = MagicMock()
    proc.communicate.return_value = (b"", b"line one\nline two\n")
    proc.returncode = 0
    monkeypatch.setattr(avr_tool, "Popen", lambda *a, **k: proc)
    with caplog.at_level(logging.DEBUG):
        out, rc = _avrdude(verbose)._execute_command(["-p", "x"])
    assert rc == 0 and out == "line one\nline two\n"
    logged = [r.getMessage() for r in caplog.records]
    assert ("avrdude: line one" in logged) is verbose
    assert ("avrdude: line two" in logged) is verbose


def test_log_environment(monkeypatch, caplog):
    monkeypatch.setattr(sys, "argv", ["firestarter", "--verbose", "fw"])
    with caplog.at_level(logging.DEBUG):
        cli_handlers._log_environment()
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert cli_handlers.version in text
    assert sys.version.split()[0] in text
    assert "firestarter --verbose fw" in text


@pytest.mark.parametrize(
    "level, expected", [(logging.DEBUG, True), (logging.INFO, False)]
)
def test_firmware_passes_verbose_to_avrdude(monkeypatch, tmp_path, level, expected):
    captured = {}

    class _Fake:
        command = "/fake/avrdude"
        config = None

        def __init__(self, **kw):
            captured.update(kw)

        def flash_firmware(self, hex_file, extra_flags=None):
            return ("", 0)

    monkeypatch.setattr(firmware, "Avrdude", _Fake)
    monkeypatch.setattr(firmware.logger, "level", firmware.logger.level)
    firmware.logger.setLevel(level)
    hex_file = tmp_path / "f.hex"
    hex_file.write_text(":00000001FF\n")
    fm = FirmwareManager(config_manager=MagicMock())
    assert fm._install_with_avrdude(
        hex_file_path=str(hex_file),
        board="uno",
        avrdude_path_override=None,
        avrdude_config_override=None,
        target_port="/dev/ttyACM0",
    )
    assert captured["verbose"] is expected
