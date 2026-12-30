"""`firestarter.api.rail_target`: the rail, target and acceptance window of a chip."""

from __future__ import annotations

import pytest

from firestarter import protocols
from firestarter.api import ChipNotFoundError, RailTarget, rail_target
from firestarter.api.voltage import _rail, window
from firestarter.database import EpromDatabase


@pytest.fixture(scope="module")
def db() -> EpromDatabase:
    return EpromDatabase()


@pytest.mark.parametrize(
    ("algorithm", "vpp_mv", "rail", "low", "high"),
    [
        # 0x0B 24-pin UV-EPROM: the direct VPE route
        (0x0B, 25000, "VPE", 23750, 25750),
        # 0x07 28-pin at 12 V: the drop route; the 500 mV floor sets the high limit
        (0x07, 12000, "VPP", 11400, 12500),
        # 0x08 32-pin at 13 V
        (0x08, 13000, "VPP", 12350, 13500),
        # 0x07 at 21 V: above the drop route's ceiling, so the direct VPE route
        (0x07, 21000, "VPE", 19950, 21630),
        # 0x10 Intel flash: the regulator drives pin 1
        (0x10, 12000, "VPE", 11400, 12500),
    ],
)
def test_rail_target_of_a_vpp_chip(algorithm, vpp_mv, rail, low, high):
    """The row is the first one of the protocol, with the VPP of the case."""
    db = EpromDatabase(skip_local_override=True)
    manufacturer, row = next(
        (m, c)
        for m, chips in db.proms.items()
        for c in chips
        if c["programming"]["algorithm"] == algorithm and c["electrical"]["vpp_mv"]
    )
    row["electrical"]["vpp_mv"] = vpp_mv
    chip = db.qualified_chip_name(row["part_number"].split(",")[0], row, manufacturer)
    t = rail_target(chip, db=db)
    assert isinstance(t, RailTarget)
    assert (t.rail, t.target_mv, t.low_mv, t.high_mv) == (rail, vpp_mv, low, high)


@pytest.mark.parametrize("chip", ["AM28C16A", "AS29F002T"])
def test_a_chip_with_no_programming_vpp_has_no_rail_target(db, chip):
    assert rail_target(chip, db=db) is None


def test_an_unknown_chip_raises(db):
    with pytest.raises(ChipNotFoundError):
        rail_target("NOT-A-CHIP-123", db=db)


def test_the_drop_route_ceiling_is_inclusive():
    ceiling = protocols.VPP_DROP_PATH_MAX_MV
    assert _rail(0x07, ceiling) == "VPP"
    assert _rail(0x07, ceiling + 1) == "VPE"
    assert _rail(0x08, ceiling + 1) == "VPE"
    assert _rail(0x0B, 12000) == "VPE"
    assert _rail(0x10, 12000) == "VPE"


@pytest.mark.parametrize(
    ("target", "low", "high"),
    [
        (12000, 11400, 12500),  # 3 % is 360 mV: the 500 mV floor applies
        (16666, 15832, 17166),  # 3 % is 499 mV (integer): the floor applies
        (16667, 15833, 17167),  # 3 % is 500 mV
        (25000, 23750, 25750),  # 3 % is 750 mV
    ],
)
def test_window_uses_the_firmware_integer_arithmetic(target, low, high):
    assert window(target) == (low, high)
