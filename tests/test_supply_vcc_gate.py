"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The supply check of the operation setup.

The firmware measures its supply and sends it at the end of MSG_OK_READY. The
host compares it with the chip's operating VCC (`CHIP_VCC_KEY`, set by
resolve_chip) before it answers the ack, so a 3.3V chip runs on a 3.3V board
and a 5V chip on a 5V board, and a mismatch needs --force.
"""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from firestarter.chip_resolver import resolve_chip
from firestarter.cli_handlers import cli
from firestarter.config import ConfigManager
from firestarter.constants import CHIP_VCC_KEY, FLAG_FORCE
from firestarter.database import EpromDatabase
from firestarter.eprom_operations import EpromOperator
from firestarter.exceptions import SupplyVoltageRefusedError
from firestarter.serial_comm import SerialCommunicator

from .conftest import AnsweringSerial, make_app_context, port_opens
from .fixtures.ready_ack import ready_ack, ready_ack_frame


def _cmd(chip_mv: int | None, flags: int = 0) -> dict:
    command = {"cmd": 1, "flags": flags}
    if chip_mv is not None:
        command[CHIP_VCC_KEY] = chip_mv
    return command


def _validate(command: dict, supply_mv: int | None) -> None:
    SerialCommunicator._validate_supply_vcc(command, supply_mv)


# 1. Pure policy


@pytest.mark.parametrize(
    ("chip_mv", "supply_mv"),
    [
        (5000, None),
        (5000, 5020),
        (5000, 4000),
        (5500, 4750),
        (4500, 4900),
        (3300, 3301),
        (3300, 3600),
        (3000, 3300),
        (3300, 2970),
    ],
)
def test_a_matching_supply_passes(chip_mv, supply_mv):
    _validate(_cmd(chip_mv), supply_mv)


@pytest.mark.parametrize(
    ("chip_mv", "supply_mv", "text"),
    [
        (3300, None, "the programmer supplies 5V"),
        (3300, 5020, "the programmer supplies 5.02V"),
        (3000, 4000, "the programmer supplies 4.00V"),
        (5000, 3301, "the programmer supplies 3.30V"),
        (4500, 3600, "the programmer supplies 3.60V"),
        (5000, 3800, "neither a 5V nor a 3.3V supply"),
        (3300, 3999, "neither a 5V nor a 3.3V supply"),
        (5000, 0, "could not measure its supply"),
        (3300, 0, "could not measure its supply"),
    ],
)
def test_a_mismatched_supply_is_refused(chip_mv, supply_mv, text):
    with pytest.raises(SupplyVoltageRefusedError) as exc_info:
        _validate(_cmd(chip_mv), supply_mv)
    message = str(exc_info.value)
    assert f"operating VCC is {chip_mv / 1000:g}V" in message
    assert text in message
    assert "--force" in message
    assert exc_info.value.chip_mv == chip_mv
    assert exc_info.value.supply_mv == supply_mv


@pytest.mark.parametrize(("chip_mv", "supply_mv"), [(3300, 5020), (5000, 3301)])
def test_force_turns_the_refusal_into_a_warning(chip_mv, supply_mv, caplog):
    with caplog.at_level(logging.WARNING):
        _validate(_cmd(chip_mv, flags=FLAG_FORCE), supply_mv)
    assert "--force" in caplog.text
    assert "can damage the chip" in caplog.text


@pytest.mark.parametrize("command", [_cmd(None), _cmd(0), {"state": 13}])
def test_a_command_without_a_chip_vcc_is_not_checked(command):
    for supply_mv in (None, 0, 3301, 3800, 5020):
        _validate(command, supply_mv)


# 2. MSG_OK_READY decode


def test_decode_reads_the_supply_after_the_identity(make_comm):
    comm = make_comm()
    body = ready_ack(1024, 4, "3.3.2:micropetal", 3301)
    comm._decode_id_frame(len(body), body)
    assert comm.firmware_identity == "3.3.2:micropetal"
    assert comm.supply_vcc_mv == 3301


def test_decode_without_the_supply_field_leaves_it_none(make_comm):
    comm = make_comm()
    body = ready_ack(1024, 4, "3.3.2:uno")
    comm._decode_id_frame(len(body), body)
    assert comm.firmware_identity == "3.3.2:uno"
    assert comm.supply_vcc_mv is None


# 3. Integration through _probe_port


def _probe(command, supply_mv):
    frame = ready_ack_frame(revision=4, identity="3.0.0:uno", supply_mv=supply_mv)
    with port_opens(AnsweringSerial(frame)):
        return SerialCommunicator._probe_port(
            port_name="/dev/null",
            baud_rate=250000,
            command_to_send=command,
            config_manager=MagicMock(),
        )


def test_probe_port_raises_the_refusal_as_itself():
    """The refusal must escape _probe_port, not end as "no programmer found"."""
    with pytest.raises(SupplyVoltageRefusedError):
        _probe(_cmd(3300), 5020)


def test_probe_port_connects_a_3v_chip_on_a_3v_board():
    assert _probe(_cmd(3300), 3301) is not None


# 4. Real database rows


@pytest.fixture(scope="module")
def db() -> EpromDatabase:
    return EpromDatabase(skip_local_override=True)


@pytest.mark.parametrize("name", ["AM27LV010", "NM27LV010@NSC"])
def test_a_3v_database_chip_runs_on_a_3v_board_only(db, name):
    command = resolve_chip(name, db=db)
    _validate(command, 3301)
    with pytest.raises(SupplyVoltageRefusedError):
        _validate(command, 5020)


def test_a_5v_database_chip_runs_on_a_5v_board_only(db):
    command = resolve_chip("W27C512", db=db)
    _validate(command, 5020)
    _validate(command, None)
    with pytest.raises(SupplyVoltageRefusedError):
        _validate(command, 3301)


# 5. The CLI shows the refusal as its text


def test_cli_read_shows_the_refusal(tmp_path):
    def _refuse(command_dict, config, **_kwargs):
        SerialCommunicator._validate_supply_vcc(command_dict, 5020)

    app = make_app_context(eprom_operator=EpromOperator(ConfigManager()))
    with patch(
        "firestarter.serial_comm.SerialCommunicator.find_and_connect",
        side_effect=_refuse,
    ):
        result = CliRunner().invoke(
            cli, ["read", "AM27LV010", str(tmp_path / "out.bin")], obj=app
        )
    assert result.exit_code == 1, result.output
    assert "operating VCC is 3.3V" in result.output
    assert "the programmer supplies 5.02V" in result.output
    assert "--force" in result.output
    assert "Communication error" not in result.output
    assert "Traceback (most recent call last)" not in result.output
