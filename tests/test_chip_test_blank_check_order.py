"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

`dev test` blank-check must run AFTER erase.

Unit-level ordering proof for `derive_plan`'s conditional blank-check
placement rule. Three placement cases are covered against the REAL on-disk
chip database (`tests.plan_corpus.REAL_DB`, an
`EpromDatabase(skip_local_override=True)` -- no serial I/O, no mocking of
the database itself):

  - M8720 (protocol 0x08, EEPROM, FLAG_CAN_ERASE set) -- an executable
    erase step exists, so blank-check moves to AFTER erase and BEFORE the
    SDP leg's six-op contiguous terminal block.
  - AM27512 (UV-EPROM) -- a pre-write blank-check is genuinely actionable
    on an irrecoverable UV write, so blank-check stays before the write
    regardless of write_scope.
  - AT28C256 (protocol 0x0D, 28C family) -- FLAG_CAN_ERASE is set for this
    family, so it shares M8720's placement: blank-check runs AFTER the
    software erase step and BEFORE the SDP leg's six-op contiguous terminal
    block.
"""

from firestarter.chip_test import (
    _SDP_LEG_STEP_ORDER,
    OP_BLANK_CHECK,
    OP_ERASE,
    derive_plan,
)

from .plan_corpus import REAL_DB

# M8720: protocol 0x08, electrical-type EEPROM, FLAG_CAN_ERASE set -- the
# established erasable fixture across this suite (see tests/test_chip_test.py
# and tests/test_dev_test_cmd.py's own fixture comments). Gets a REAL,
# executable erase step at write_scope="full".
_CHIP_ERASABLE = "M8720"
# AM27512: electrical-type UV-EPROM (is_uv_eprom exact axis). A pre-write
# blank-check here is genuinely actionable -- the write is irrecoverable and
# only UV light erases.
_CHIP_UV = "AM27512"
_CHIP_AUTO_ERASE_28C = "AT28C256"


def test_m8720_full_blank_check_moves_after_erase_before_sdp_leg():
    """An executable erase step exists, so blank-check moves to
    immediately after it -- and the SDP leg (M8720 is a measured REFUSE
    chip, so its six ops are NA here) stays a contiguous
    terminal block strictly after blank-check."""
    plan = derive_plan(_CHIP_ERASABLE, REAL_DB, write_scope="full")
    ops = [s.op for s in plan.steps]

    assert OP_ERASE in ops, "fixture setup error: M8720 must have an erase step"
    assert OP_BLANK_CHECK in ops

    blank_check_index = ops.index(OP_BLANK_CHECK)
    erase_index = ops.index(OP_ERASE)
    assert blank_check_index > erase_index, (
        f"blank-check (index {blank_check_index}) must run AFTER erase "
        f"(index {erase_index}) on an erasable part"
    )

    blank_check_step = next(s for s in plan.steps if s.op == OP_BLANK_CHECK)
    assert blank_check_step.supported is True

    for sdp_op in _SDP_LEG_STEP_ORDER:
        assert sdp_op in ops, f"fixture setup error: SDP leg op {sdp_op!r} missing"
        sdp_index = ops.index(sdp_op)
        assert sdp_index > blank_check_index, (
            f"SDP leg op {sdp_op!r} (index {sdp_index}) must stay strictly "
            f"after blank-check (index {blank_check_index}) -- the leg must "
            "remain a contiguous terminal block"
        )


def test_am27512_uv_blank_check_position_is_unchanged():
    """A pre-write blank-check is genuinely actionable on an irrecoverable
    UV write, so it stays at index 2, before the write, and supported."""
    plan = derive_plan(_CHIP_UV, REAL_DB, write_scope="full")
    ops = [s.op for s in plan.steps]
    assert ops.index(OP_BLANK_CHECK) == 2

    blank_check_step = next(s for s in plan.steps if s.op == OP_BLANK_CHECK)
    assert blank_check_step.supported is True


def test_at28c256_blank_check_runs_after_the_software_erase():
    """Protocol 0x0D has a software chip erase. The erase step
    (index 4) precedes blank-check (index 5), so blank-check is the erase's
    oracle and runs, as for M8720. The SDP leg's six ops stay a contiguous
    terminal block after it."""
    plan = derive_plan(_CHIP_AUTO_ERASE_28C, REAL_DB, write_scope="full")
    ops = [s.op for s in plan.steps]

    assert OP_ERASE in ops, "fixture setup error: AT28C256 must have an erase step"
    blank_check_index = ops.index(OP_BLANK_CHECK)
    erase_index = ops.index(OP_ERASE)
    assert blank_check_index == 5, (
        f"blank-check must sit at the exact measured index 5 (moved from "
        f"the old index 2), got {blank_check_index}"
    )
    assert erase_index == 4, (
        f"erase must sit at the exact measured index 4, got {erase_index}"
    )
    assert blank_check_index > erase_index, (
        f"blank-check (index {blank_check_index}) must run AFTER erase "
        f"(index {erase_index})"
    )

    blank_check_step = next(s for s in plan.steps if s.op == OP_BLANK_CHECK)
    assert blank_check_step.supported is True

    for sdp_op in _SDP_LEG_STEP_ORDER:
        assert sdp_op in ops, f"fixture setup error: SDP leg op {sdp_op!r} missing"
        sdp_index = ops.index(sdp_op)
        assert sdp_index > blank_check_index, (
            f"SDP leg op {sdp_op!r} (index {sdp_index}) must stay strictly "
            f"after blank-check (index {blank_check_index}) -- the leg "
            "must remain a contiguous terminal block"
        )


def test_m8720_full_plan_has_exactly_one_blank_check_and_one_erase_step():
    """Non-vacuity leg: the index comparisons above cannot pass by accident
    on a duplicated op -- M8720's write_scope="full" plan has exactly one
    OP_BLANK_CHECK step and exactly one OP_ERASE step."""
    plan = derive_plan(_CHIP_ERASABLE, REAL_DB, write_scope="full")
    ops = [s.op for s in plan.steps]
    assert ops.count(OP_BLANK_CHECK) == 1
    assert ops.count(OP_ERASE) == 1
