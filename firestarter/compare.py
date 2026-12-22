"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The one streaming comparison engine, shared by every host-side EPROM compare.

`eprom_operations.py` (`verify_eprom`, `check_eprom_blank`, the pre-write
blank guard) and `chip_test.py` (`classify_fingerprint`) both import this
module, so it must import neither.

Import-set invariant (checked by an AST-based test): this module's top-level
import set is a subset of {"__future__", "dataclasses", "typing"}. A
function-local lazy import of `click`, `firestarter.eprom_operations`,
`firestarter.chip_test` or `firestarter.serial_comm` is forbidden too: it
makes an import cycle with the modules that use this one.
"""

from __future__ import annotations

from dataclasses import dataclass, field

MAX_RETAINED_RANGES: int = 64
"""The cap on retained mismatch ranges. Past this many coalesced ranges,
`CompareAccumulator` stops retaining new `MismatchRange` objects but keeps
counting exactly -- `extra_ranges` and `extra_bytes` come from running
counters, never from a list length, so the totals stay exact arbitrarily far
past the cap. The alternating worst case (every other byte differs) on a
512 KiB part produces roughly 262144 coalesced ranges; the cap is what keeps
`--full`'s output bounded at 65 lines regardless of device size.
"""

# The four locked outcome labels -- never coerce an ambiguous distribution
# into one of the first three; fall back to indeterminate.
# `chip_test.classify_fingerprint` imports these.
FP_BLANK_CONTACT = "blank/contact"
FP_ADDRESS_LINE = "address-line"
FP_TRANSPORT = "transport"
FP_INDETERMINATE = "indeterminate"
FP_MATCH = "match"

# Candidate thresholds -- direction is HIGH-confidence, the exact numbers
# are tunable. A wrong number only produces more `indeterminate`, never a
# false confident label.
_FF_RATIO_THRESHOLD = 0.98  # blank/contact: >= this fraction of actual == 0xFF
_BIT_CLUSTER_THRESHOLD = 0.9  # address-line: >= this fraction of mismatches
# share one polarity of one high address bit


@dataclass
class Fingerprint:
    """Verdict + raw evidence for a single expected-vs-actual byte compare.

    `chip_test.py` re-exports this name, so importers can also resolve it
    from `chip_test`.
    """

    total: int
    bad: int
    bad_pct: float
    classification: str
    evidence: dict = field(default_factory=dict)


@dataclass
class MismatchRange:
    """One coalesced run of consecutive mismatching offsets.

    `start` and `end` are absolute chip addresses, both inclusive.
    """

    start: int
    end: int
    count: int


@dataclass
class CompareResult:
    """The structured verdict produced by `CompareAccumulator.finalise()`.

    Compare and render are separate: the pre-write blank guard and
    `dev test` use this structured result without an echoed report.
    """

    total: int
    """The region length the caller asked to compare, in bytes. Defaulted by
    `finalise()` to `compared`; a caller that knows the declared region size
    up front (e.g. `verify_eprom`'s file length) overrides it after the
    call, since this is a plain, caller-mutable dataclass."""

    compared: int
    """Bytes actually compared. Equal to `total` on a complete compare;
    smaller when the compare was aborted or stopped early."""

    compared_start: int
    """Absolute address of the first byte actually compared."""

    compared_end: int
    """Absolute address of the last byte actually compared, inclusive.
    Equals `compared_start - 1` when nothing was compared."""

    bad: int
    """Exact count of mismatching bytes -- never capped, unlike `ranges`."""

    ranges: list[MismatchRange]
    """Coalesced mismatch ranges, retained up to the accumulator's
    `max_ranges`. A fresh list on every `finalise()` call, so mutating it
    cannot reach back into the accumulator."""

    extra_ranges: int
    """Count of further coalesced ranges beyond the retained list, from a
    running counter -- never derived from `len(ranges)`."""

    extra_bytes: int
    """Bytes belonging to those unretained ranges, from a running counter,
    exact past the cap."""

    aborted: bool
    """True when the compare stopped before reaching `total` ON PURPOSE
    (a host-initiated stop), as distinct from simply having
    compared fewer bytes than declared for some other reason."""

    fingerprint: Fingerprint | None = None
    """Populated by `CompareAccumulator.finalise()` via `classify_streamed`
    -- every `finalise()` call sets this, clean or mismatching, so a
    caller never has to ask separately."""

    ff_count: int = 0
    """Count of actual bytes equal to `0xFF` among the bytes actually
    compared -- `classify_streamed`'s blank/contact ratio numerator.
    A running counter, not recomputed from `ranges`."""

    first_offset: int | None = None
    """Offset of the first mismatching byte, relative to the accumulator's
    `addr_base` -- `None` when `bad == 0`. Matches the batch
    `classify_fingerprint`'s `evidence["first_offset"]` exactly."""

    first_actual: int | None = None
    """The actual byte value read at `first_offset` -- `None` when
    `bad == 0`. The host-side pre-write blank guard refuses with a message
    naming the first non-blank address AND the value read there, and this
    is the only place on the compare path that value exists. Never surfaced
    by `render_compare_lines`: compare output prints no expected or actual
    byte values, and a blank-guard refusal is not a compare report."""

    bit_set_counts: dict[int, int] = field(default_factory=dict)
    """Per absolute-address bit index, the running count of mismatching
    bytes whose address has that bit set. Populated online for every
    candidate bit `CompareAccumulator.feed()` could see so far -- the
    correct candidate-bit RANGE (`8 <= k < (compared_length - 1).bit_length()`)
    is only knowable at `finalise()`, so `classify_streamed` is what filters
    this dict down to the keys the batch classifier would have emitted."""


class CompareAccumulator:
    """The single streaming divergence implementation.

    `feed()` is called once per chunk as bytes arrive off the wire (see
    `verify_eprom`'s `process_data_chunk_callback`). Three-tier per-chunk
    cost, cheapest first: a running-counter update (`ff_count`, running
    compared total) done at C level; an equality fast path that closes any
    open range and returns without touching a single byte in Python; and,
    only for a chunk that actually differs, a per-chunk list of differing
    offsets whose length is bounded by the chunk size and which goes out of
    scope at the end of `feed`.

    This shape is load-bearing. Never keep a device-sized offset list. A
    per-chunk list bounded by the chunk size and discarded at the chunk
    boundary is fine, and about eleven times faster than a list-free
    per-byte, per-bit nested loop (about 20 seconds over 512 KiB). The
    equality fast path takes a clean 512 KiB compare to 0.002 seconds. Do
    not write the version that avoids lists.
    """

    def __init__(
        self, *, addr_base: int = 0, max_ranges: int = MAX_RETAINED_RANGES
    ) -> None:
        self._addr_base = addr_base
        self._max_ranges = max_ranges
        self._compared = 0
        self._compared_start: int | None = None
        self._compared_end: int | None = None
        self._bad = 0
        self._ff_count = 0
        self._first_offset: int | None = None
        self._first_actual: int | None = None
        self._set_count: dict[int, int] = {}
        self._ranges: list[MismatchRange] = []
        self._open_range: MismatchRange | None = None
        self._extra_ranges = 0
        self._extra_bytes = 0

    @property
    def has_mismatch(self) -> bool:
        """True once at least one mismatching byte has been fed."""
        return self._bad > 0

    def feed(self, address: int, expected: bytes, actual: bytes) -> None:
        """Fold one chunk into the running totals.

        `address` is the absolute chip address of `actual[0]`. `expected`
        and `actual` are assumed the same length -- the pull callback that
        builds `expected` is what guarantees that by construction.
        """
        chunk_len = len(actual)
        if chunk_len == 0:
            return

        # Tier 1: running-counter updates, both at C level.
        self._ff_count += actual.count(0xFF)
        self._compared += chunk_len
        if self._compared_start is None:
            self._compared_start = address
        self._compared_end = address + chunk_len - 1

        # Tier 2: equality fast path -- a clean chunk never touches a
        # single byte in Python beyond the comparison itself.
        if expected == actual:
            self._close_open_range()
            return

        # Tier 3: a per-chunk offset list, bounded by chunk_len and
        # discarded at the end of this call -- NOT a device-sized list.
        # The peak allocation stays under tests/test_compare.py's
        # PEAK_ALLOCATION_CEILING_BYTES.
        offs = [o for o in range(chunk_len) if expected[o] != actual[o]]
        # Tier 4: this branch is defensive, not dead. With the equal-length
        # contract in this method's
        # docstring held, Tier 2 has already returned for every chunk
        # with no differing offset, so `offs` is never empty here. It is
        # reachable only when a caller passes an `expected` longer than
        # `actual` and equal over `actual`'s length -- Tier 2's
        # `expected == actual` is then False, yet no offset differs -- while
        # a shorter `expected` raises `IndexError` in the comprehension
        # above first. A contract violation of that shape then
        # closes the open range and returns here, instead of indexing
        # `offs[0]` on an empty list below.
        if not offs:
            self._close_open_range()
            return

        if self._first_offset is None:
            self._first_offset = address + offs[0] - self._addr_base
            self._first_actual = actual[offs[0]]
        self._bad += len(offs)

        # Per-bit clustering evidence for classify_streamed. The
        # bit loop is outside the offset loop, never nested per offset.
        top_addr = address + chunk_len - 1
        max_bit = max(top_addr.bit_length(), 9)
        for k in range(8, max_bit):
            mask = 1 << k
            self._set_count[k] = self._set_count.get(k, 0) + sum(
                1 for o in offs if (address + o) & mask
            )

        for o in offs:
            abs_addr = address + o
            if self._open_range is not None and abs_addr == self._open_range.end + 1:
                self._open_range.end = abs_addr
                self._open_range.count += 1
            else:
                self._close_open_range()
                self._open_range = MismatchRange(start=abs_addr, end=abs_addr, count=1)

    def _close_open_range(self) -> None:
        if self._open_range is None:
            return
        # The cap bounds what is SHOWN (the retained `_ranges` list),
        # never what is COUNTED: a range past `_max_ranges` still adds to
        # `_extra_ranges`/`_extra_bytes` exactly, so `render_compare_lines`'s
        # tail line and any consumer reading these counters directly stay
        # exact arbitrarily far past the cap. A count or classification must
        # never read as covering more of the device than was actually
        # counted, and the retained-range cap must never narrow what got
        # counted.
        if len(self._ranges) < self._max_ranges:
            self._ranges.append(self._open_range)
        else:
            self._extra_ranges += 1
            self._extra_bytes += self._open_range.count
        self._open_range = None

    def finalise(
        self, *, repeat_divergent: bool | None = None, aborted: bool = False
    ) -> CompareResult:
        """Close any open range and return a fresh, immutable-to-us
        `CompareResult`, with `fingerprint` already populated via
        `classify_streamed` -- clean or mismatching, every
        `finalise()` call classifies, so no caller has to ask separately.
        `repeat_divergent` forwards straight through to `classify_streamed`.

        `total` defaults to `compared` -- a caller that knows the declared
        region size up front overrides `result.total` afterwards, since
        `CompareResult` is a plain, caller-mutable dataclass. That override
        happens AFTER this call, so `classify_streamed` (and the bucket line
        `render_compare_lines` derives from it) always reasons about
        `compared`, never a region size the accumulator was never told.
        """
        self._close_open_range()
        compared_start = (
            self._compared_start
            if self._compared_start is not None
            else self._addr_base
        )
        compared_end = (
            compared_start - 1 if self._compared_end is None else self._compared_end
        )
        result = CompareResult(
            total=self._compared,
            compared=self._compared,
            compared_start=compared_start,
            compared_end=compared_end,
            bad=self._bad,
            ranges=list(self._ranges),
            extra_ranges=self._extra_ranges,
            extra_bytes=self._extra_bytes,
            aborted=aborted,
            ff_count=self._ff_count,
            first_offset=self._first_offset,
            first_actual=self._first_actual,
            bit_set_counts=dict(self._set_count),
        )
        result.fingerprint = classify_streamed(
            result, repeat_divergent=repeat_divergent
        )
        return result


# ---------------------------------------------------------------------------
# Shared byte-diff-offset primitive -- owned here, imported by both sides
# ---------------------------------------------------------------------------
#
# `diff_summary` is the ONE divergence primitive `classify_fingerprint`
# (chip_test.py, via `classify_streamed` below) and `_dispatch_read`'s
# multi-run consistency check both consume -- do NOT add a second parallel
# divergence implementation elsewhere in this codebase.
# `chip_test.py` imports this function; it does not reimplement it.


@dataclass
class DiffSummary:
    """Byte-diff summary: the compared length, the mismatch count, the
    mismatch percentage and the first mismatching offset. No offset list."""

    cmp_len: int
    bad: int
    pct: float
    first_offset: int | None


def diff_summary(expected: bytes, actual: bytes) -> DiffSummary:
    """Byte-diff two buffers over their common prefix; never raises.

    Feeds a single `CompareAccumulator` rather than materialising a list of
    every mismatching offset. `pct` is `100.0 * bad / cmp_len` when
    `cmp_len` is non-zero, `0.0` otherwise, and an empty or unequal-length
    pair compares over the shorter buffer without raising.
    """
    cmp_len = min(len(expected), len(actual))
    acc = CompareAccumulator()
    acc.feed(0, expected[:cmp_len], actual[:cmp_len])
    result = acc.finalise()
    pct = 100.0 * result.bad / cmp_len if cmp_len else 0.0
    return DiffSummary(
        cmp_len=cmp_len,
        bad=result.bad,
        pct=pct,
        first_offset=result.first_offset,
    )


def classify_streamed(
    result: CompareResult, *, repeat_divergent: bool | None = None
) -> Fingerprint:
    """Classify a streamed `CompareResult` into one of five buckets.

    This is the divergence classifier `chip_test.classify_fingerprint`
    delegates to -- there is exactly one implementation of this math, here.
    Reproduces the batch classifier's output bit for bit
    (the corpus in `tests/test_compare.py` checks it), including its two
    traps:

    - The candidate bit-clustering range is `8 <= k < (cmp_len - 1).bit_length()`
      where `cmp_len` is `result.compared` -- the number of bytes actually
      compared, NOT an absolute address. `result.bit_set_counts` was
      accumulated online using each chunk's own absolute top address as an
      upper bound (a superset when `addr_base` is non-zero, since the base
      itself inflates that bound), so this function is what narrows the
      final `evidence["bit_clustering"]` dict down to exactly the keys the
      batch classifier would have emitted -- computing the correct range
      any earlier is impossible, since the total compared length is only
      known once the compare ends.
    - `suspected_line` selection scans `k` ascending from 8 and keeps a
      STRICTLY greater score, so a tie resolves to the lowest bit -- the
      `range(8, max_bit)` iteration order below preserves that.

    Classification order is LOCKED, identical to the batch classifier:
      1. blank/contact  -- cheapest, most common false-PASS source
      2. address-line   -- power-of-two high-bit clustering
      3. match          -- zero mismatches, checked AFTER buckets 1 and 2 so
                            an all-0xFF perfect compare stays blank/contact.
      4. transport       -- scattered + non-repeatable across N>=2 runs
      5. indeterminate   -- fallback; NEVER coerce an ambiguous distribution
                            into a confident label.
    """
    cmp_len = result.compared
    bad = result.bad
    bad_pct = 100.0 * bad / cmp_len if cmp_len else 0.0

    ff_ratio = (result.ff_count / cmp_len) if cmp_len else 0.0

    evidence: dict = {
        "ff_ratio": ff_ratio,
        "repeat_divergent": repeat_divergent,
        "first_offset": result.first_offset,
        "bit_clustering": {},
    }

    # 1. blank/contact: read-back is near-all 0xFF (un-driven bus / contact
    # fault). Checked first regardless of whether there are zero mismatches
    # (a perfect verify) or the pattern never matched at all.
    if ff_ratio >= _FF_RATIO_THRESHOLD:
        return Fingerprint(
            total=cmp_len,
            bad=bad,
            bad_pct=bad_pct,
            classification=FP_BLANK_CONTACT,
            evidence=evidence,
        )

    # 2. address-line: mismatches concentrate on one polarity of a single
    # high address bit (A8+). Candidate bits are restricted to those that
    # can actually vary within [0, cmp_len), i.e. 8 <= k < (cmp_len-1).bit_length();
    # bits at or above that never toggle within the compared region and
    # would spuriously "cluster" at 100% (see this function's docstring).
    suspected_line = None
    best_score = 0.0
    if bad and cmp_len > (1 << 8):
        max_bit = (cmp_len - 1).bit_length()
        for k in range(8, max_bit):
            set_count = result.bit_set_counts.get(k, 0)
            clear_count = bad - set_count
            score = max(set_count, clear_count) / bad
            evidence["bit_clustering"][k] = score
            if score > best_score:
                best_score = score
                suspected_line = k

    if suspected_line is not None and best_score >= _BIT_CLUSTER_THRESHOLD:
        evidence["suspected_line"] = suspected_line
        evidence["cluster_score"] = best_score
        return Fingerprint(
            total=cmp_len,
            bad=bad,
            bad_pct=bad_pct,
            classification=FP_ADDRESS_LINE,
            evidence=evidence,
        )

    if bad == 0:
        return Fingerprint(
            total=cmp_len,
            bad=bad,
            bad_pct=bad_pct,
            classification=FP_MATCH,
            evidence=evidence,
        )

    # 3. transport: scattered (no dominant high bit, checked above) AND
    # non-repeatable across the N>=2 runs (caller-supplied signal from
    # run1-vs-run2 divergence -- the uno328pb signature).
    if repeat_divergent is True:
        return Fingerprint(
            total=cmp_len,
            bad=bad,
            bad_pct=bad_pct,
            classification=FP_TRANSPORT,
            evidence=evidence,
        )

    # 4. indeterminate: never coerce an ambiguous distribution.
    return Fingerprint(
        total=cmp_len,
        bad=bad,
        bad_pct=bad_pct,
        classification=FP_INDETERMINATE,
        evidence=evidence,
    )


def render_compare_lines(result: CompareResult) -> list[str]:
    """Render `result` into the compare report lines.

    Returns, in order: one string per retained range in exactly the form
    `Mismatch 0xSTART-0xEND (N bytes)` with START and END as six-digit
    uppercase hex; then, when `result.extra_ranges` is non-zero, one
    tail line built from `extra_ranges` and `extra_bytes`; then, when
    `result.fingerprint` is populated (finalise() always populates it),
    exactly one bucket summary line in the form `{classification},
    {bad} bad of {compared} compared of {total} (0xSTART-0xEND)`,
    always last. Emits no expected value and no actual value anywhere.
    Performs no echo and imports no `click`.

    The span is printed alongside the bucket because a compare
    that stopped early only ever saw a prefix, and the blank/contact bucket
    fires on a blank ratio at or above 0.98 -- so a short mostly-blank
    prefix could otherwise read as a confident whole-chip verdict. The span
    makes a truncated sample unmistakable.
    """
    lines = [
        f"Mismatch 0x{r.start:06X}-0x{r.end:06X} ({r.count} bytes)"
        for r in result.ranges
    ]
    if result.extra_ranges:
        lines.append(
            f"… and {result.extra_ranges} more ranges, {result.extra_bytes} bytes"
        )
    if result.fingerprint is not None:
        fp = result.fingerprint
        lines.append(
            f"{fp.classification}, {fp.bad} bad of {result.compared} compared "
            f"of {result.total} "
            f"(0x{result.compared_start:06X}-0x{result.compared_end:06X})"
        )
    return lines
