"""
Frozen `DiagnosticReport` shape builders for the blast-radius invariance
harness.

Every shape in `SHAPE_IDS` is built by a plain function registered in
`_BUILDERS`, dispatched through `build_shape(shape_id)`. Each builder
constructs a REAL `DiagnosticReport` -- no dict-shaped stand-in, no
reimplementation of `dedup_fingerprint` -- so the hash asserted in
`FROZEN_HASHES` is always taken off the same object production hashes.
There is no deserializer in this module or anywhere else in the tree; the
committed `to_dict()` JSON snapshots beside this module are output-only.

`RESERVED_SHAPE_IDS` holds `shape_id` names that are claimed but not yet
built. A reserved name never enters `SHAPE_IDS`, so the completeness pin
over `SHAPE_IDS` stays exact. The set is empty; the module-level assertion
below enforces the rule when a name is added.

`REAL_DB` is `tests.plan_corpus.REAL_DB`, an
`EpromDatabase(skip_local_override=True)`: without `skip_local_override=True`,
a developer's own `~/.firestarter/database.json` override could move a frozen
hash on one machine and nowhere else. Every `derive_plan`-based builder
shares this one instance. The operator doubles come from
`tests/fixtures/operator_doubles.py`.

The hand-specified builders (`sst27sf512-six-step`,
`sst27sf512-six-step-readback-gated`, `gh47-sst27sf512-pass`,
`gh28-m27c512-fail`, `gh20-at28c256-fail`, `gh23-w27e257-fail`,
`synthetic-arm4-no-ok`, `synthetic-arm4-empty-results`,
`prune03-synthesized-fingerprint-match`) are constructed directly via
`build_shape_from_step_specs`, not derived by `derive_plan`. Each one pins
the hash function against a chip name production never emits, or
reproduces a filed community hash whose exact verdict/classification vector
is transcribed from an issue body, or exercises the one `build_db_diff` arm
no real `derive_plan` sweep reaches. The tracer `sst27sf512-six-step` uses
the UPPERCASE chip name `SST27SF512`, not the lowercase raw CLI token
`sst27sf512`, so it does not match any real `run_plan` output for this
chip. It pins the hash FUNCTION itself, immune to `chip_database.json`
regeneration.

The real-path builders (`m27c512-full-all-ok`,
`m27c512-full-blank-check-bad`, `m27c512-full-canonical-name`,
`m27c512-full-comma-joined-name`, `m27c512-full-runs-1`,
`at28c256-full-all-ok-sdp`, `sst27sf512-full-all-ok`,
`w27e257-full-all-ok`, `uv-slot-write-pass`,
`attr01-status-axis-transport-fault`) go through the REAL `derive_plan` ->
`run_plan` -> `DiagnosticReport` path, mirroring
`firestarter/cli_handlers.py:2374-2431` -- the sole production
construction site -- exactly: `chip` is the raw CLI token, `protocol` is
`str(prog["algorithm"])` read off
`REAL_DB.convert_to_programmer(REAL_DB.get_eprom(chip))`. A generator
regeneration or a plan-shape change (SDP-step pruning, canonical naming)
moves these shapes. Each real-path builder that is called directly is
cached with `functools.cache` -- `derive_plan`/`run_plan` are paid once per
shape, not once per call site. The two canonical-naming derivatives
(`m27c512-full-canonical-name`, `m27c512-full-comma-joined-name`) are built
through `_clone_with_chip_override`, which deep-copies the cached base's
`results` and `plan` -- a mutation through either derivative therefore
cannot move the cached base's frozen hash, and the derivatives themselves
stay uncached so a mutation leg on one never leaks into the other. The
tracer's hand-specified builder, which IS mutated by the planted-mutation
tests, stays uncached for the same reason.
"""

from __future__ import annotations

import copy
import functools
from collections.abc import Callable
from dataclasses import replace as _dataclass_replace
from typing import Any

from firestarter.chip_test import (
    Fingerprint,
    Plan,
    StepResult,
    WriteTarget,
    derive_plan,
    run_plan,
)
from firestarter.diagnostic_report import AutoCapture, DiagnosticReport, TransportHealth
from firestarter.exceptions import SerialError

from ..fake_chip import WriteInitPreflightChip
from ..plan_corpus import REAL_DB
from .operator_doubles import mock_operator, sdp_aware_operator

_HOST_VERSION = "3.0.0b10"


def build_shape_from_step_specs(
    *,
    chip: str,
    protocol: str,
    step_specs: list[tuple[str, str, str | None, str]],
    run_counts: dict[str, int] | None = None,
    coverage_policy: str | None = None,
) -> DiagnosticReport:
    """General builder: a directly-constructed `DiagnosticReport`,
    generalizing `tests/test_diagnostic_report.py`'s `_minimal_report` and
    `_coverage_report`.

    `step_specs` is `(op, verdict, fingerprint_classification, reason)`
    tuples; `fingerprint_classification=None` means no `Fingerprint` is
    attached -- the non-destructive/graceful-degradation shape.

    `run_counts` is an optional `{op: run_count}` mapping stamped onto the
    built `StepResult.run_count` values AFTER construction -- the same
    post-construction seam `_coverage_report` uses for `write_target` -- so
    the real `repeat_policy_tag` fires. `StepResult.run_count` defaults to
    `0`, so an unstamped shape produces no repeat-policy tag at all.

    `coverage_policy` is an optional `region_policy` string; when given, a
    real `WriteTarget` is stamped onto the first `"write"` step's result so
    the real `coverage_tag` fires. Neither tag is ever appended by hand --
    both come out of `firestarter.chip_test.repeat_policy_tag` and
    `firestarter.chip_test.coverage_tag` exactly as production computes
    them.
    """
    results: list[StepResult] = []
    for op, verdict, cls, reason in step_specs:
        fingerprint = (
            Fingerprint(total=10, bad=0, bad_pct=0.0, classification=cls)
            if cls is not None
            else None
        )
        results.append(
            StepResult(op=op, verdict=verdict, reason=reason, fingerprint=fingerprint)
        )

    if run_counts:
        for result in results:
            if result.op in run_counts:
                result.run_count = run_counts[result.op]

    if coverage_policy is not None:
        write_result = next((r for r in results if r.op == "write"), None)
        if write_result is not None:
            write_result.write_target = WriteTarget(
                region=(0xFF00, 256),
                pattern=b"\xa5" * 256,
                masked=False,
                bits_cleared=0,
                bits_retained=0,
                current_source="tests.fixtures.report_shapes",
                region_policy=coverage_policy,
            )

    auto_capture = AutoCapture(
        host_version=_HOST_VERSION,
        chip=chip,
        protocol=protocol,
    )
    return DiagnosticReport(
        auto_capture=auto_capture,
        transport=TransportHealth(),
        plan=Plan(name=chip),
        results=results,
    )


def _build_sst27sf512_six_step() -> DiagnosticReport:
    """The hand-specified tracer shape. With the evidence-gated read-back, a
    passing write cannot produce `indeterminate`: the step's own outcome is
    the evidence, nothing disagrees, so its fingerprint is synthesized
    `match`, never a device read result. This shape's frozen hash is
    measured off THIS step vector, never transcribed. Not
    `derive_plan`-derived -- see the module docstring for why."""
    return build_shape_from_step_specs(
        chip="SST27SF512",
        protocol="7",
        step_specs=[
            ("id", "OK", None, ""),
            ("read", "OK", None, ""),
            ("write", "OK", "match", ""),
            ("verify", "OK", "match", ""),
            ("erase", "OK", None, ""),
            ("blank-check", "OK", None, ""),
        ],
    )


def _build_sst27sf512_six_step_readback_gated() -> DiagnosticReport:
    """The evidence gate's OTHER branch: the branch the evidence-gated
    read-back does NOT prune away. A step whose own cycle FAILED (verdict
    `marginal`, never `BAD` -- `BAD` routes `build_db_diff` to the
    community-fail arm, not the inconclusive one)
    keeps its real device read-back and its real `indeterminate`
    classification, because the evidence-gated read-back only elides the
    read for a step nothing disagrees with. Paired with the tracer above:
    freezing both halves means a change landing on neither value is as
    visible as one landing on the wrong one. This shape populates
    `LADDER_PINS`' INCONCLUSIVE arm."""
    return build_shape_from_step_specs(
        chip="SST27SF512",
        protocol="7",
        step_specs=[
            ("id", "OK", None, ""),
            ("read", "OK", None, ""),
            ("write", "marginal", "indeterminate", ""),
            ("verify", "marginal", "indeterminate", ""),
            ("erase", "OK", None, ""),
            ("blank-check", "OK", None, ""),
        ],
    )


def _build_gh47_sst27sf512_pass() -> DiagnosticReport:
    """Hand-transcribed from a filed community report's fenced step vector,
    reproducing the filed dedup fingerprint
    `f9dbc31dcd27` through the real `dedup_fingerprint` rather than
    inheriting the literal. `steps[].fingerprint` serialises as a bare
    classification STRING, not an object -- transcribing it as an object
    silently drops every classification and the hash will not reproduce.
    Carries both discriminator tags: `run_counts` stamps the six real ops
    to 1 and every SDP-leg op to 0 so `repeat_policy_tag` fires for real,
    and `coverage_policy` stamps a real `WriteTarget` on the write step so
    `coverage_tag` fires for real. Neither tag is ever appended by hand."""
    return build_shape_from_step_specs(
        chip="sst27sf512",
        protocol="7",
        step_specs=[
            ("id", "OK", None, ""),
            ("read", "OK", None, ""),
            ("write", "OK", "indeterminate", ""),
            ("verify", "OK", "indeterminate", ""),
            ("erase", "OK", None, ""),
            ("blank-check", "OK", None, ""),
            ("write-baseline-b", "NA", None, ""),
            ("write-baseline-a", "NA", None, ""),
            ("sdp-lock", "NA", None, ""),
            ("write-inhibited", "NA", None, ""),
            ("sdp-unlock", "NA", None, ""),
            ("write-restored", "NA", None, ""),
        ],
        run_counts={
            "id": 1,
            "read": 1,
            "write": 1,
            "verify": 1,
            "erase": 1,
            "blank-check": 1,
            "write-baseline-b": 0,
            "write-baseline-a": 0,
            "sdp-lock": 0,
            "write-inhibited": 0,
            "sdp-unlock": 0,
            "write-restored": 0,
        },
        coverage_policy="full-device",
    )


def _build_gh28_m27c512_fail() -> DiagnosticReport:
    """Hand-transcribed from a filed report's fenced step vector, reproducing
    the filed fingerprint `31547956e56b`. The filed report (schema 1.2)
    carries no `repeat_policy_tag`/`coverage_tag`, so neither tag is
    stamped."""
    return build_shape_from_step_specs(
        chip="m27c512",
        protocol="7",
        step_specs=[
            ("id", "OK", None, ""),
            ("read", "OK", None, ""),
            ("blank-check", "OK", None, ""),
            ("write", "BAD", "indeterminate", ""),
            ("verify", "BAD", "indeterminate", ""),
            ("erase", "NA", None, ""),
        ],
    )


def _build_gh20_at28c256_fail() -> DiagnosticReport:
    """Hand-transcribed from a filed report's fenced step vector, reproducing
    the filed fingerprint `00e121446ceb`. No tags. This fingerprint is
    shared by three filed reports -- a real THREE-member dedup group
    `count_agreeing` (`tools/parse_devtest_issue.py:164`) reads off the
    embedded hash and never re-hashes, so a re-key of this shape resets
    that group's promotion count permanently. See the dedicated test
    `test_gh20_shape_reproduces_the_shared_three_issue_fingerprint` in
    `tests/test_blast_radius_invariance.py`."""
    return build_shape_from_step_specs(
        chip="at28c256",
        protocol="13",
        step_specs=[
            ("id", "NA", None, ""),
            ("read", "OK", None, ""),
            ("blank-check", "BAD", None, ""),
            ("write", "BAD", "indeterminate", ""),
            ("verify", "BAD", "indeterminate", ""),
            ("erase", "NA", None, ""),
        ],
    )


def _build_gh23_w27e257_fail() -> DiagnosticReport:
    """Hand-transcribed from a filed report's fenced step vector, reproducing
    the filed fingerprint `7a89fcea856a`. No tags. The two BAD steps carry
    the `blank/contact` classification bucket, NOT `indeterminate` -- the
    single most likely transcription error against the `gh28-m27c512-fail`
    and `gh20-at28c256-fail` shapes above, which both carry `indeterminate` on their BAD steps."""
    return build_shape_from_step_specs(
        chip="w27e257",
        protocol="7",
        step_specs=[
            ("id", "OK", None, ""),
            ("read", "OK", None, ""),
            ("blank-check", "OK", None, ""),
            ("write", "BAD", "blank/contact", ""),
            ("verify", "BAD", "blank/contact", ""),
            ("erase", "OK", None, ""),
        ],
    )


def _build_synthetic_arm4_no_ok() -> DiagnosticReport:
    """`build_db_diff`'s fourth (fallback) arm fires when no step reports
    OK, and no real `derive_plan` output reaches it -- measurement found
    zero of 2031 swept plans with every step unsupported -- so this
    synthetic shape is the only way to pin it (the `shape_id` prefix says
    so). No tags."""
    return build_shape_from_step_specs(
        chip="M8720",
        protocol="0x08",
        step_specs=[
            ("read", "NA", None, ""),
            ("write", "SKIPPED", None, ""),
        ],
    )


def _build_synthetic_arm4_empty_results() -> DiagnosticReport:
    """The same fallback arm reached with an EMPTY results list. Kept on
    chip `M8720`/protocol `0x08` for the hash itself -- `build_db_diff`
    reads `support_status` off a name argument that is independent of
    this builder's `auto_capture.chip` and derives disposition/ladder
    purely from the results list, so the acceptance check below calls
    `build_db_diff` with the chip name `m27c512` (one the shipped database
    actually carries) while keeping these synthetic (empty) results; that
    substitution is a verification-time convenience only and is not
    reflected in the frozen hash, which is computed off `M8720`/`0x08`."""
    return build_shape_from_step_specs(
        chip="M8720",
        protocol="0x08",
        step_specs=[],
    )


def _build_real_path_report(
    *, chip: str, write_scope: str, operator: Any, runs: int
) -> DiagnosticReport:
    """Real-path construction, mirroring
    `firestarter/cli_handlers.py:2374-2431` -- the SOLE production
    `DiagnosticReport` construction site -- exactly: `chip` is the raw CLI
    token, `protocol` is `str(prog["algorithm"])` read off
    `REAL_DB.convert_to_programmer(REAL_DB.get_eprom(chip))`, never a
    re-derivation.

    `operator.check_eprom_id` is stamped with the chip's REAL `chip-id`
    from the DB before `run_plan` -- `_dispatch_id` (`chip_test.py:2603`)
    compares the operator's detected id against `eprom_data["chip-id"]`
    and reports BAD on a mismatch, closing the destructive gate. An
    arbitrary placeholder id (harmless for at28c256, whose `chip-id` is
    the falsy `0`) would silently turn every OTHER chip's `id` step BAD
    and cascade into every destructive step reading SKIPPED under the
    gate -- none of the registered shapes wants a deliberate id mismatch."""
    plan = derive_plan(chip, REAL_DB, write_scope=write_scope)
    full = REAL_DB.get_eprom(chip)
    expected_chip_id = (full or {}).get("chip-id")
    operator.check_eprom_id.return_value = (True, expected_chip_id or 0x1234)
    results = run_plan(plan, operator, REAL_DB, runs=runs, allow_single_run=(runs == 1))
    prog = REAL_DB.convert_to_programmer(full)
    auto_capture = AutoCapture(
        host_version=_HOST_VERSION,
        chip=chip,
        protocol=str(prog.get("algorithm")),
    )
    return DiagnosticReport(
        auto_capture=auto_capture,
        transport=TransportHealth(),
        plan=plan,
        results=results,
    )


def _clone_with_chip_override(
    report: DiagnosticReport, chip_override: str
) -> DiagnosticReport:
    """A clone of `report` with `auto_capture.chip` replaced -- used by
    the two canonical-naming shapes, which stamp a different
    `auto_capture.chip` onto a plan/results pair DERIVED from the all-OK
    real-path builder's output, so `derive_plan`/`run_plan` run only once
    for an identical plan. The clone owns its own `results` and `plan` via
    `copy.deepcopy`, so a mutation leg on this clone cannot write through
    to `m27c512-full-all-ok`'s cached `results` and move its frozen hash."""
    auto_capture = _dataclass_replace(report.auto_capture, chip=chip_override)
    return DiagnosticReport(
        auto_capture=auto_capture,
        transport=report.transport,
        plan=copy.deepcopy(report.plan),
        results=copy.deepcopy(report.results),
    )


@functools.cache
def _build_m27c512_full_all_ok() -> DiagnosticReport:
    """m27c512 is a UV part: under the fixed-return double, `write` and
    `verify` land SKIPPED because no slot satisfies the write
    monotonicity witness -- the honestly-measured shape, not a write that
    silently occurred."""
    return _build_real_path_report(
        chip="m27c512", write_scope="full", operator=mock_operator(), runs=2
    )


@functools.cache
def _build_m27c512_full_blank_check_bad() -> DiagnosticReport:
    """The UV `run_count` collapse row: moves the hash through the
    `blank-check` verdict triple, NOT through `repeat_policy_tag` -- the
    collapsed write/verify steps carry `run_count == 0`, and
    `repeat_policy_tag` fires only on `run_count == 1`."""
    return _build_real_path_report(
        chip="m27c512",
        write_scope="full",
        # check_eprom_blank's "not blank" verdict is 1.
        operator=mock_operator(check_eprom_blank=1),
        runs=2,
    )


def _build_m27c512_full_canonical_name() -> DiagnosticReport:
    """A canonical-naming variant: the all-OK shape with
    `auto_capture.chip` overridden to `M27C512`. Frozen so a change that
    normalises `parts[0]` reddens against a row that already names the
    consequence."""
    return _clone_with_chip_override(_build_m27c512_full_all_ok(), "M27C512")


def _build_m27c512_full_comma_joined_name() -> DiagnosticReport:
    """The all-OK shape with `auto_capture.chip` overridden to the full
    comma-joined `part_number` alias list `M27C512,M27V512` -- the other
    canonical-naming variant, frozen for the same reason as
    `m27c512-full-canonical-name` above."""
    return _clone_with_chip_override(_build_m27c512_full_all_ok(), "M27C512,M27V512")


@functools.cache
def _build_m27c512_full_runs_1() -> DiagnosticReport:
    """The all-OK shape run with `runs=1`: the real `repeat_policy_tag`
    fires on the read step's `run_count` of one and appends the degraded
    marker -- never a tag string appended by hand."""
    return _build_real_path_report(
        chip="m27c512", write_scope="full", operator=mock_operator(), runs=1
    )


@functools.cache
def _build_at28c256_full_all_ok_sdp() -> DiagnosticReport:
    """A genuinely all-OK AT28C256 run through the stateful SDP-aware
    double lands on `build_db_diff`'s SECOND arm with an EMPTY ladder
    state, because its SDP leg attaches `indeterminate` fingerprints in
    every arm."""
    return _build_real_path_report(
        chip="at28c256", write_scope="full", operator=sdp_aware_operator(), runs=2
    )


@functools.cache
def _build_sst27sf512_full_all_ok() -> DiagnosticReport:
    """A non-SDP all-OK shape: reaches `build_db_diff`'s THIRD arm with
    ladder state `community-reported`. Without at least one non-SDP all-OK
    shape the harness cannot see the ladder flip at all."""
    return _build_real_path_report(
        chip="sst27sf512", write_scope="full", operator=mock_operator(), runs=2
    )


@functools.cache
def _build_w27e257_full_all_ok() -> DiagnosticReport:
    """The second non-SDP all-OK shape, reaching the same
    THIRD arm as `sst27sf512-full-all-ok`."""
    return _build_real_path_report(
        chip="w27e257", write_scope="full", operator=mock_operator(), runs=2
    )


def _build_uv_slot_write_pass() -> DiagnosticReport:
    """The shape that exercises a real UV masked slot write.
    `mock_operator`'s `read_eprom` returns `True` while writing no file,
    so `_read_region` gets `b""`,
    every UV slot is unevaluable and `_resolve_write_target` refuses --
    which is why `m27c512-full-all-ok`'s write and verify are `SKIPPED`
    with `run_count=0` despite its name. This builder needs a
    chip-modelling double instead, and is firmware-faithful in the sense
    that matters: `WriteInitPreflightChip` returns `False` and records
    `last_firmware_error_code` exactly as `eprom_operations.
    _run_state_machine` does, rather than raising, on a firmware write-init
    refusal.

    The double is constructed at the `m27c512` memory size read off
    `REAL_DB` (never a hard-coded literal) and seeded with data at
    `[0x0000:0x0100]` -- OUTSIDE `uv_slot_starts`' top-down first slot,
    which sits at the HIGH end of the device -- so the part holds prior
    content while its write target slot stays virgin. That is the
    precondition of a UV slot write.

    Real-path, same as every other registered real-path
    shape: `_build_real_path_report(chip="m27c512", write_scope="full",
    operator=<the seeded double>, runs=2)` so the frozen hash is a hash
    of what the engine actually produces -- the real witness, the real
    explicit `blank_check_requested=False` keyword, the real firmware
    pre-flight check it clears, and the real adjudicated
    blank-check verdict.
    """
    full = REAL_DB.get_eprom("m27c512") or {}
    mem_size = int(full.get("memory-size", 0) or 0)
    chip = WriteInitPreflightChip(mem_size, uv=True)
    chip.data[0x0000:0x0100] = bytes(range(256))
    return _build_real_path_report(
        chip="m27c512", write_scope="full", operator=chip, runs=2
    )


def _build_prune03_synthesized_fingerprint_match() -> DiagnosticReport:
    """Pins the exact lowercase `match` literal inside
    `dedup_fingerprint`'s pre-image grammar directly, independent of the
    engine that produces it, so a change that respells the bucket (a
    typo, a case change, a rename) reddens here first rather than only
    inside `chip_test.py`'s own behaviour tests. Hand-specified with a
    chip/protocol pair no other registered shape uses
    (`PRUNE03-SYNTH-CHIP`/`0`), so this hash cannot collide with any
    real-path or hand-specified builder above."""
    return build_shape_from_step_specs(
        chip="PRUNE03-SYNTH-CHIP",
        protocol="0",
        step_specs=[
            ("id", "OK", None, ""),
            ("read", "OK", None, ""),
            ("write", "OK", "match", ""),
            ("verify", "OK", "match", ""),
            ("erase", "OK", None, ""),
            ("blank-check", "OK", None, ""),
        ],
    )


def _build_attr01_status_axis_transport_fault() -> DiagnosticReport:
    """Pins the exported `status` key at the literal `ERROR` on a real
    transport-faulted step, and pins the result axis at `VERDICT_SKIPPED`
    -- never a chip `BAD` -- so a change that respells either value, or
    re-points the transport arm's verdict, or reopens the destructive-write
    gate on this path, reddens in the frozen corpus first rather than only
    inside `chip_test.py`'s own behaviour tests. Real-path: the operator
    double's `check_eprom_id.side_effect` is set to a `SerialError` AFTER
    the double is built, which `unittest.mock.Mock` resolves ahead of the
    `return_value` `_build_real_path_report` stamps onto that same
    attribute -- `side_effect` takes precedence over `return_value`
    whenever both are set. Uses chip
    `m27c512`, already exercised by a registered all-OK real-path shape
    above, so `derive_plan` coverage is understood rather than novel."""
    operator = mock_operator()
    operator.check_eprom_id.side_effect = SerialError("synthetic transport fault")
    return _build_real_path_report(
        chip="m27c512", write_scope="full", operator=operator, runs=2
    )


_BUILDERS: dict[str, Callable[[], DiagnosticReport]] = {
    "sst27sf512-six-step": _build_sst27sf512_six_step,
    "sst27sf512-six-step-readback-gated": _build_sst27sf512_six_step_readback_gated,
    "gh47-sst27sf512-pass": _build_gh47_sst27sf512_pass,
    "gh28-m27c512-fail": _build_gh28_m27c512_fail,
    "gh20-at28c256-fail": _build_gh20_at28c256_fail,
    "gh23-w27e257-fail": _build_gh23_w27e257_fail,
    "synthetic-arm4-no-ok": _build_synthetic_arm4_no_ok,
    "synthetic-arm4-empty-results": _build_synthetic_arm4_empty_results,
    "m27c512-full-all-ok": _build_m27c512_full_all_ok,
    "m27c512-full-blank-check-bad": _build_m27c512_full_blank_check_bad,
    "m27c512-full-canonical-name": _build_m27c512_full_canonical_name,
    "m27c512-full-comma-joined-name": _build_m27c512_full_comma_joined_name,
    "m27c512-full-runs-1": _build_m27c512_full_runs_1,
    "at28c256-full-all-ok-sdp": _build_at28c256_full_all_ok_sdp,
    "sst27sf512-full-all-ok": _build_sst27sf512_full_all_ok,
    "w27e257-full-all-ok": _build_w27e257_full_all_ok,
    "prune03-synthesized-fingerprint-match": _build_prune03_synthesized_fingerprint_match,
    "attr01-status-axis-transport-fault": _build_attr01_status_axis_transport_fault,
    "uv-slot-write-pass": _build_uv_slot_write_pass,
}

SHAPE_IDS: tuple[str, ...] = tuple(sorted(_BUILDERS))

FROZEN_HASHES: dict[str, str] = {
    "sst27sf512-six-step": "7fb88e0b07d6",
    "sst27sf512-six-step-readback-gated": "ff974e416dca",
    "gh47-sst27sf512-pass": "f9dbc31dcd27",
    "gh28-m27c512-fail": "31547956e56b",
    "gh20-at28c256-fail": "00e121446ceb",
    "gh23-w27e257-fail": "7a89fcea856a",
    "synthetic-arm4-no-ok": "f90dfe1a44f7",
    "synthetic-arm4-empty-results": "8d6208d00be7",
    "m27c512-full-all-ok": "6d3afbc52315",
    "m27c512-full-blank-check-bad": "e42f1567967a",
    "m27c512-full-canonical-name": "776846bf2dc8",
    "m27c512-full-comma-joined-name": "37ad34d39a19",
    "m27c512-full-runs-1": "e4838f7bb1d3",
    # Includes the supported 0x0D blank-check step after the software erase.
    "at28c256-full-all-ok-sdp": "9f2503490e2f",
    "sst27sf512-full-all-ok": "14d306256076",
    "w27e257-full-all-ok": "3a9f95aba65e",
    "prune03-synthesized-fingerprint-match": "3b83a55efb3a",
    "attr01-status-axis-transport-fault": "93cef8030c40",
    "uv-slot-write-pass": "927571e5110f",
}

RESERVED_SHAPE_IDS: frozenset[str] = frozenset()

assert not (set(SHAPE_IDS) & RESERVED_SHAPE_IDS), (
    "a shape_id was frozen under a reserved name; "
    f"collision: {set(SHAPE_IDS) & RESERVED_SHAPE_IDS}"
)


def build_shape(shape_id: str) -> DiagnosticReport:
    """Dispatch `shape_id` to its builder. Raises `KeyError` naming
    `SHAPE_IDS` on an unregistered id, rather than returning `None`."""
    if shape_id not in _BUILDERS:
        raise KeyError(f"unknown shape_id {shape_id!r}; known: {SHAPE_IDS}")
    return _BUILDERS[shape_id]()
