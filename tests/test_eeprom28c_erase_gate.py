"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The erase rule of the protocol 0x0D parts.

The 0x0D firmware erase is the datasheet Chip Erase with VH on /OE. The host
allows it only for a row with the catalog `can_erase` fact, and without the
software data protection facts or with the `oe_chip_erase` datasheet fact. The rule lives in
`erase_support.erase_accepted`, so the erase flag, `info`, `dev test` and
`erase` agree.

Coverage:
  1. THE PREDICATE -- from the record fields only.
  2. COUPLING TO THE DATABASE -- the 0x0D rows that get the erase flag are
     exactly the rows with `can_erase`, and without the SDP facts or with
     `oe_chip_erase`.
  3. THE CLI -- `erase` on a refused part prints one refusal line and never
     reaches the operator or the hardware; `--ignore-unsupported` exits 0 with
     the same output; a part with the Chip Erase reaches the operator.
  4. DEV TEST -- no erase step is planned for a refused part, and the reason
     says why; a part with the Chip Erase keeps its erase step.
  5. THE RAIL -- `rail_target` gives a Chip Erase part the VH window on VPE.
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

# 1. The predicate


def _record(protocol=0x0D, can_erase=True, off_before=False, on_after=False, oe=False):
    return {
        "protocol-id": protocol,
        "electrical-type": "EEPROM",
        "can-erase": can_erase,
        "protect-off-before": off_before,
        "protect-on-after": on_after,
        "oe-chip-erase": oe,
    }


@pytest.mark.parametrize(
    ("record", "oe_chip_erase"),
    [
        (_record(), True),
        (_record(can_erase=False), False),
        (_record(on_after=True), False),
        (_record(off_before=True), False),
        (_record(off_before=True, on_after=True), False),
        (_record(off_before=True, on_after=True, oe=True), True),
        (_record(can_erase=False, on_after=True, oe=True), False),
        (_record(protocol=0x06, oe=True), False),
        (_record(protocol=0x06), False),
        ({"protocol-id": 0x0D}, False),
    ],
)
def test_predicate(record, oe_chip_erase):
    assert eeprom28c_erase_gate.oe_chip_erase(record) is oe_chip_erase
    assert eeprom28c_erase_gate.is_affected(record) is (
        record.get("protocol-id") == 0x0D and not oe_chip_erase
    )


def test_the_gate_does_not_touch_other_protocols():
    record = _record(protocol=0x06, can_erase=False)
    assert eeprom28c_erase_gate.is_affected(record) is False
    assert erase_accepted(record) is True


# 2. Coupling to the database


def test_the_0x0d_rows_with_the_erase_flag_follow_the_catalog_facts():
    kept = 0
    refused = 0
    for mfg, chip in all_rows(REAL_DB):
        prog = chip["programming"]
        if prog["algorithm"] != 0x0D:
            continue
        expected = (
            chip["electrical"]["type"] in ("EEPROM", "Flash/EEPROM")
            and prog.get("can_erase") is True
            and (
                prog.get("oe_chip_erase") is True
                or not (prog.get("protect_off_before") or prog.get("protect_on_after"))
            )
        )
        record = REAL_DB.map_chip_record(chip, mfg)
        wire = REAL_DB.convert_to_programmer(record)
        assert bool(wire["flags"] & FLAG_CAN_ERASE) is expected, chip["part_number"]
        assert erase_accepted(record) is expected, chip["part_number"]
        kept += expected
        refused += not expected
    assert kept and refused


# 3. The CLI


def _app():
    operator = Mock(spec=EpromOperator)
    operator.erase_eprom.return_value = True
    hardware = Mock(spec=HardwareManager)
    return make_app_context(
        db=REAL_DB, eprom_operator=operator, hardware_manager=hardware
    )


@pytest.mark.parametrize("chip", ["AT28C64B", "AT28C040", "X2864AP"])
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


@pytest.mark.parametrize(
    "chip", ["AT28C16", "AT28C64", "28C64A", "AT28C256", "AT28C010"]
)
def test_cli_erase_on_a_part_with_the_chip_erase_reaches_the_operator(chip):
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


@pytest.mark.parametrize("chip", ["AT28C64B", "AT28C040"])
def test_dev_test_plans_no_erase_for_a_refused_part(chip):
    step = _erase_step(chip)
    assert step.supported is False
    assert "no chip erase that the programmer can use" in step.reason


@pytest.mark.parametrize("chip", ["AT28C16", "AT28C256"])
def test_dev_test_keeps_the_erase_for_a_part_with_the_chip_erase(chip):
    assert _erase_step(chip).supported is True


# 5. The rail


@pytest.mark.parametrize("chip", ["AT28C16", "AT28C256"])
def test_rail_target_of_a_chip_erase_part_is_vh_on_vpe(chip):
    target = rail_target(chip, db=REAL_DB)
    assert target is not None
    assert target.rail == "VPE"
    assert (target.target_mv, target.low_mv, target.high_mv) == (12000, 11500, 12500)


def test_rail_target_of_a_refused_0x0d_part_is_none():
    assert rail_target("AT28C64B", db=REAL_DB) is None
