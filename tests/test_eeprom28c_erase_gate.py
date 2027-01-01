"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The erase of the protocol 0x0D parts.

The 0x0D firmware erase is the datasheet Chip Erase with VH on /OE. The host
sends it for every electrically erasable 0x0D row; the operator sets the rail.
The rule lives in `erase_support.erase_accepted`, so the erase flag, `info`,
`dev test` and `erase` agree.

Coverage:
  1. COUPLING TO THE DATABASE -- every electrically erasable 0x0D row gets the
     erase flag, also a row with the software data protection facts or without
     the catalog `can_erase` fact.
  2. THE CLI -- `erase` on a 0x0D part reaches the operator.
  3. DEV TEST -- a 0x0D part keeps its erase step.
  4. THE RAIL -- `rail_target` gives a 0x0D part the VH window on VPE.
"""

from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from firestarter import chip_test, eeprom28c_erase_gate
from firestarter.api import rail_target
from firestarter.cli_handlers import cli
from firestarter.constants import FLAG_CAN_ERASE
from firestarter.eprom_operations import EpromOperator
from firestarter.erase_support import erase_accepted
from firestarter.hardware import HardwareManager

from .conftest import make_app_context
from .plan_corpus import REAL_DB, all_rows

_ERASABLE_TYPES = ("EEPROM", "Flash/EEPROM")

# 1. Coupling to the database


def test_every_electrically_erasable_0x0d_row_gets_the_erase_flag():
    with_sdp = 0
    without_can_erase = 0
    for mfg, chip in all_rows(REAL_DB):
        prog = chip["programming"]
        if prog["algorithm"] != eeprom28c_erase_gate.EEPROM_28C_PROTOCOL_ID:
            continue
        expected = chip["electrical"]["type"] in _ERASABLE_TYPES
        record = REAL_DB.map_chip_record(chip, mfg)
        wire = REAL_DB.convert_to_programmer(record)
        assert bool(wire["flags"] & FLAG_CAN_ERASE) is expected, chip["part_number"]
        assert erase_accepted(record) is expected, chip["part_number"]
        if expected and (
            prog.get("protect_off_before") or prog.get("protect_on_after")
        ):
            with_sdp += 1
        if expected and not prog.get("can_erase"):
            without_can_erase += 1
    assert with_sdp and without_can_erase


# 2. The CLI


def _app():
    operator = Mock(spec=EpromOperator)
    operator.erase_eprom.return_value = True
    hardware = Mock(spec=HardwareManager)
    return make_app_context(
        db=REAL_DB, eprom_operator=operator, hardware_manager=hardware
    )


@pytest.mark.parametrize(
    "chip",
    [
        "AT28C16",
        "AT28C64",
        "28C64A",
        "AT28C256",
        "AT28C010",
        "AT28C64B",
        "AT28C040",
        "X2864AP",
        "X2816A",
    ],
)
def test_cli_erase_on_a_0x0d_part_reaches_the_operator(chip):
    app = _app()
    result = CliRunner().invoke(cli, ["erase", chip], obj=app)
    assert result.exit_code == 0, result.output
    app.eprom_operator.erase_eprom.assert_called_once()


# 3. Dev test


def _erase_step(name):
    plan = chip_test.derive_plan(name, REAL_DB, write_scope="full")
    steps = [s for s in plan.steps if s.op == chip_test.OP_ERASE]
    assert len(steps) == 1, [s.op for s in plan.steps]
    return steps[0]


@pytest.mark.parametrize("chip", ["AT28C16", "AT28C256", "AT28C64B", "AT28C040"])
def test_dev_test_keeps_the_erase_for_a_0x0d_part(chip):
    assert _erase_step(chip).supported is True


# 4. The rail


@pytest.mark.parametrize("chip", ["AT28C16", "AT28C256", "AT28C64B", "AT28C040"])
def test_rail_target_of_a_0x0d_part_is_vh_on_vpe(chip):
    target = rail_target(chip, db=REAL_DB)
    assert target is not None
    assert target.rail == "VPE"
    assert (target.target_mv, target.low_mv, target.high_mv) == (
        eeprom28c_erase_gate.CHIP_ERASE_MV,
        eeprom28c_erase_gate.CHIP_ERASE_LOW_MV,
        eeprom28c_erase_gate.CHIP_ERASE_HIGH_MV,
    )
