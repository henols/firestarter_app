"""`firestarter.api.chip_operations`: the erase, blank check and chip ID a chip supports."""

from __future__ import annotations

import pytest

from firestarter.api import (
    ChipNotFoundError,
    ChipOperations,
    EraseUnsupportedError,
    OperationSupport,
    checks,
    chip_operations,
)
from firestarter.api import operations as ops
from firestarter.constants import FLAG_CAN_ERASE
from firestarter.database import EpromDatabase
from firestarter.protocols import SRAM_PROTOCOL_IDS


@pytest.fixture(scope="module")
def db() -> EpromDatabase:
    return EpromDatabase()


YES = OperationSupport(True)


@pytest.mark.parametrize(
    ("chip", "erase", "blank", "chip_id"),
    [
        # UV-EPROM with an ID: UV light erases it
        ("27C256", OperationSupport(False, ops.NO_ERASE_UV), YES, YES),
        # electrically erasable 27C-pinout EEPROM
        ("W27C512", YES, YES, YES),
        # 28C EEPROM with no ID in the database
        ("AT28C16", YES, YES, OperationSupport(False, ops.NO_CHIP_ID)),
        # flash4: the erase command sets the erase flag itself
        ("W29C040", YES, YES, YES),
        # SRAM and NVRAM: no erase, no blank state
        (
            "62256",
            OperationSupport(False, ops.NO_ERASE_SRAM),
            OperationSupport(False, ops.NO_BLANK_SRAM),
            OperationSupport(False, ops.NO_CHIP_ID),
        ),
        (
            "DS1220(RW)",
            OperationSupport(False, ops.NO_ERASE_SRAM),
            OperationSupport(False, ops.NO_BLANK_SRAM),
            OperationSupport(False, ops.NO_CHIP_ID),
        ),
    ],
)
def test_chip_operations(db, chip, erase, blank, chip_id):
    assert chip_operations(chip, db=db) == ChipOperations(chip, erase, blank, chip_id)


@pytest.mark.parametrize("chip", ["AM28C16A", "AT28C64B", "AT28C040"])
def test_a_28c_eeprom_without_the_oe_chip_erase_has_a_blank_check_but_no_erase(
    db, chip
):
    result = chip_operations(chip, db=db)
    assert not result.erase.supported
    assert chip in result.erase.reason
    assert "no chip erase that the programmer can use" in result.erase.reason
    assert result.blank_check == YES


def test_an_unknown_chip_raises(db):
    with pytest.raises(ChipNotFoundError):
        chip_operations("NOT-A-CHIP-123", db=db)


def _erase_command_accepts(db: EpromDatabase, name: str) -> bool:
    """What the `erase` command does: the erase flag of the data it sends, or a refusal."""
    record = db.get_eprom(name)
    try:
        data = checks.erase_chip_data(name, db.convert_to_programmer(record), record)
    except EraseUnsupportedError:
        return False
    return bool(data.get("flags", 0) & FLAG_CAN_ERASE)


def test_every_chip_agrees_with_the_operations(db):
    for name in db.chip_names():
        record = db.get_eprom(name)
        result = chip_operations(name, db=db)
        assert result.erase.supported == _erase_command_accepts(db, name), name
        sram = record["protocol-id"] in SRAM_PROTOCOL_IDS
        assert result.blank_check.supported == (not sram), name
        assert result.chip_id.supported == bool(record.get("chip-id")), name
        for support in (result.erase, result.blank_check, result.chip_id):
            assert support.supported == (support.reason == ""), name
