"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

UV slot writes: the host path of a `dev test` write on a UV part that already
holds data outside the target slot.

The firmware does no blank check before a write and the host has no pre-write
guard, so the slot write is accepted. The pre-write `blank-check` step still
finds the part not blank; the engine adjudicates that UV finding to SKIPPED
so the run folds to `PASS`. This module does NOT prove the hardware claim
that a physical UV EPROM accepts the write.

Test taxonomy:

    test_uv_slot_write_on_a_non_blank_part_reaches_pass_with_run_count_two
      -- the claim itself.
    test_the_blank_check_adjudication_is_what_lifts_the_run_to_pass
      -- the PASS is produced by the adjudication, not by the run
      happening to contain no BAD for some other reason.
    test_uv_slot_write_preserves_the_not_blank_finding
      -- the finding survives the verdict change (Q7).
    test_a_non_uv_blank_check_failure_is_still_bad
      -- the adjudication is not always-on.
"""

from __future__ import annotations

import copy
import re
from unittest.mock import Mock

from firestarter import chip_test as ct
from firestarter import submit as sub
from firestarter.diagnostic_report import AutoCapture, DiagnosticReport, TransportHealth

from .fake_chip import WriteInitPreflightChip
from .fixtures.operator_doubles import OPERATOR_METHODS
from .plan_corpus import REAL_DB


def _result(results, op):
    for r in results:
        if r.op == op:
            return r
    raise AssertionError(f"no result for op {op!r} in {[r.op for r in results]}")


def _seeded_m27c512_double() -> tuple[WriteInitPreflightChip, dict]:
    """A `WriteInitPreflightChip` at the real `m27c512` memory size, seeded
    with content OUTSIDE `uv_slot_starts`' top-down first slot (the target
    write slot at the HIGH end of the device stays virgin). This is UV-01's
    precondition, and the same shape as Phase 83's bench-proven 16-byte
    write at `0x0000`."""
    full = REAL_DB.get_eprom("m27c512") or {}
    mem_size = int(full.get("memory-size", 0) or 0)
    chip = WriteInitPreflightChip(mem_size, uv=True)
    chip.data[0x0000:0x0100] = bytes(range(256))
    return chip, full


def test_uv_slot_write_on_a_non_blank_part_reaches_pass_with_run_count_two() -> None:
    """The criterion-4 core: a UV part holding data outside the target slot
    accepts the slot write and the two-cycle run folds to
    `submit.overall_verdict(results) == "PASS"` with the write and verify
    steps' `run_count == 2`. `overall_verdict` is asserted directly on
    `report.results`, never on a `to_dict()` key -- `DiagnosticReport.
    to_dict()` carries `run_status`, not `overall_verdict`; the only route
    to the world is `submit.build_title`."""
    chip, full = _seeded_m27c512_double()
    plan = ct.derive_plan("m27c512", REAL_DB, write_scope="full")
    results = ct.run_plan(plan, chip, REAL_DB, runs=2)
    write = _result(results, ct.OP_WRITE)
    verify = _result(results, ct.OP_VERIFY)
    assert write.verdict == ct.VERDICT_OK
    assert write.run_count == 2
    assert verify.verdict == ct.VERDICT_OK
    assert verify.run_count == 2
    assert sub.overall_verdict(results) == "PASS"
    prog = REAL_DB.convert_to_programmer(full)
    report = DiagnosticReport(
        auto_capture=AutoCapture(
            host_version="0.0.0",
            chip="m27c512",
            protocol=str(prog.get("algorithm")),
        ),
        transport=TransportHealth(),
        plan=plan,
        results=results,
    )
    title = sub.build_title(report, "m27c512")
    assert re.match(r"^\[dev test\] m27c512 — PASS \([0-9a-f]{12}\)$", title)


def test_the_blank_check_adjudication_is_what_lifts_the_run_to_pass() -> None:
    """The write step going OK is not the criterion. Deep-copying the same results and forcing only the
    `blank-check` verdict back to `BAD` must fold to `FAIL` -- proving the
    `PASS` above was produced by the adjudication, not by the run happening
    to contain no `BAD` for some other reason."""
    chip, _full = _seeded_m27c512_double()
    plan = ct.derive_plan("m27c512", REAL_DB, write_scope="full")
    results = ct.run_plan(plan, chip, REAL_DB, runs=2)
    assert sub.overall_verdict(results) == "PASS"
    forced = copy.deepcopy(results)
    _result(forced, ct.OP_BLANK_CHECK).verdict = ct.VERDICT_BAD
    assert sub.overall_verdict(forced) == "FAIL"


def test_uv_slot_write_preserves_the_not_blank_finding() -> None:
    """Q1a: the same run's `blank-check` result carries `verdict ==
    "SKIPPED"` (never `NA`, which was rejected precisely because
    `_reason_text` suppresses an `NA` row's reason to `-` and would destroy
    the finding this step exists to surface), a non-empty `reason`,
    `error_code == 176` (`MSG_ERR_NOT_BLANK`), and
    `submit._reason_text(verdict, reason)` returns the reason VERBATIM."""
    chip, _full = _seeded_m27c512_double()
    plan = ct.derive_plan("m27c512", REAL_DB, write_scope="full")
    results = ct.run_plan(plan, chip, REAL_DB, runs=2)
    blank_check = _result(results, ct.OP_BLANK_CHECK)
    assert blank_check.verdict == ct.VERDICT_SKIPPED
    assert blank_check.reason
    assert blank_check.error_code == 176
    assert sub._reason_text(blank_check.verdict, blank_check.reason) == (
        blank_check.reason
    )


def test_a_non_uv_blank_check_failure_is_still_bad() -> None:
    """The adjudication must fire ONLY on a UV plan's pre-write blank-check
    (`Step.uv_prewrite` at its `False` default here) -- a non-UV part that
    is not blank after an erase is still a real tool-health failure. Uses
    `Mock(spec=OPERATOR_METHODS)` rather than a chip-modelling double: no
    chip state is needed, and `spec=` keeps a typo'd operator method an
    `AttributeError` rather than a silently-truthy `Mock`."""
    operator = Mock(spec=OPERATOR_METHODS)
    # 202-05 D-10: check_eprom_blank's "not blank" verdict is now 1.
    operator.check_eprom_blank.return_value = 1
    step = ct.Step(op=ct.OP_BLANK_CHECK, supported=True, reason="")
    ed = ct.resolve_chip("m27c512", db=REAL_DB)
    result = ct._dispatch_step("m27c512", step, ed, operator, runs=1)
    assert result.verdict == ct.VERDICT_BAD
