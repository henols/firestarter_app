"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Erase refusal for the protocol 0x0D parts without the software chip erase.

Only some 28C EEPROMs decode the six-byte chip erase code. On any other part
the 0x0D firmware erase would store its command bytes as data and report
success. The refusal lives in `erase_support.erase_accepted`, so the erase
flag, `info`, `dev test` and `erase` agree.

Coverage:
  1. THE PREDICATE -- True for a 0x0D row without the fact (fail closed);
     False for a 0x0D row with it and for every other protocol.
  2. COUPLING TO THE DATABASE -- the 0x0D rows that keep the erase are exactly
     the rows of tools/software_chip_erase.json.
  3. THE CLI -- `erase` on a refused part prints one refusal line and never
     reaches the operator or the hardware; `--ignore-unsupported` exits 0 with
     the same output; a part with the software chip erase reaches the operator.
  4. DEV TEST -- no erase step is planned for a refused part, and the reason
     says why; a part with the software chip erase keeps its erase step.
"""

from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from firestarter import chip_test, eeprom28c_erase_gate
from firestarter.cli_handlers import cli
from firestarter.constants import FLAG_CAN_ERASE
from firestarter.eprom_operations import EpromOperator
from firestarter.erase_support import erase_accepted
from firestarter.hardware import HardwareManager
from tools import build_db

from .conftest import make_app_context
from .plan_corpus import REAL_DB, all_rows

# 1. The predicate


@pytest.mark.parametrize(
    ("algorithm", "software_chip_erase", "expected"),
    [
        (0x0D, None, True),
        (0x0D, False, True),
        (0x0D, 1, True),
        (0x0D, True, False),
        (0x06, None, False),
        (0x05, None, False),
        (0x07, None, False),
        (None, None, False),
    ],
)
def test_predicate(algorithm, software_chip_erase, expected):
    assert eeprom28c_erase_gate.is_affected(algorithm, software_chip_erase) is expected


# 2. Coupling to the database


def test_the_0x0d_rows_that_keep_the_erase_are_exactly_the_listed_rows():
    listed = set(build_db.load_software_chip_erase(build_db.SOFTWARE_CHIP_ERASE_FILE))
    assert listed
    kept = set()
    for mfg, chip in all_rows(REAL_DB):
        if chip["programming"]["algorithm"] != 0x0D:
            continue
        accepted = erase_accepted(
            chip["electrical"]["type"],
            0x0D,
            chip["programming"].get("software_chip_erase"),
        )
        wire = REAL_DB.convert_to_programmer(REAL_DB.map_chip_record(chip, mfg))
        assert bool(wire["flags"] & FLAG_CAN_ERASE) == accepted, chip["part_number"]
        if accepted:
            kept.add((mfg, chip["part_number"]))
    assert kept == listed


def test_every_dip24_2816_row_is_refused():
    dip24 = [c for _, c in all_rows(REAL_DB) if c["pinout"] == "DIP24_2816"]
    assert dip24
    for chip in dip24:
        assert eeprom28c_erase_gate.is_affected(
            chip["programming"]["algorithm"],
            chip["programming"].get("software_chip_erase"),
        ), chip["part_number"]


# 3. The CLI


def _app():
    operator = Mock(spec=EpromOperator)
    operator.erase_eprom.return_value = True
    hardware = Mock(spec=HardwareManager)
    return make_app_context(
        db=REAL_DB, eprom_operator=operator, hardware_manager=hardware
    )


@pytest.mark.parametrize("chip", ["AT28C16", "AT28C64B", "X2864AP"])
def test_cli_erase_on_a_refused_part_refuses_before_any_hardware_call(chip):
    app = _app()
    result = CliRunner().invoke(cli, ["erase", chip], obj=app)
    assert result.exit_code == 1
    assert result.output.splitlines() == [eeprom28c_erase_gate.refusal_text(chip)]
    app.eprom_operator.erase_eprom.assert_not_called()
    assert app.hardware_manager.method_calls == []


def test_cli_erase_ignore_unsupported_exits_0_with_the_same_line():
    refused = CliRunner().invoke(cli, ["erase", "X2816A"], obj=_app())
    ignored_app = _app()
    ignored = CliRunner().invoke(
        cli, ["erase", "X2816A", "--ignore-unsupported"], obj=ignored_app
    )
    assert refused.exit_code == 1
    assert ignored.exit_code == 0
    assert ignored.output == refused.output
    ignored_app.eprom_operator.erase_eprom.assert_not_called()


@pytest.mark.parametrize("chip", ["AT28C256", "AT28C010"])
def test_cli_erase_on_a_part_with_the_software_chip_erase_reaches_the_operator(chip):
    app = _app()
    result = CliRunner().invoke(cli, ["erase", chip], obj=app)
    assert result.exit_code == 0, result.output
    app.eprom_operator.erase_eprom.assert_called_once()


def test_refusal_text_names_the_chip_and_the_way_to_clear_it():
    text = eeprom28c_erase_gate.refusal_text("at28c64b")
    assert "\n" not in text
    assert "AT28C64B" in text
    assert "0xFF" in text


# 4. Dev test


def _erase_step(name):
    plan = chip_test.derive_plan(name, REAL_DB, write_scope="full")
    steps = [s for s in plan.steps if s.op == chip_test.OP_ERASE]
    assert len(steps) == 1, [s.op for s in plan.steps]
    return steps[0]


@pytest.mark.parametrize("chip", ["AT28C16", "AT28C64B"])
def test_dev_test_plans_no_erase_for_a_refused_part(chip):
    step = _erase_step(chip)
    assert step.supported is False
    assert "no software chip erase" in step.reason


def test_dev_test_keeps_the_erase_for_a_part_with_the_software_chip_erase():
    assert _erase_step("AT28C256").supported is True
