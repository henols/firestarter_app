"""Host-side write-progress tests.

**Real chip used throughout this module:** ``w27c512`` (``W27C512,W27E512`` in
``firestarter/data/chip_database.json``, algorithm 7 / protocol ``0x07``
EPROM_STD, ``memory-size`` 65536). ``tests/test_write_response_budget.py``
uses the same real part for the write path.

**The four traps this module pins:**

1. **The MAIN-phase loop must not raise on a DATA frame.**
   ``_main_phase_send_data``'s response loop raises
   ``EpromOperationError("Programmer did not request data chunk, got {type}: "
   "{message}")`` on a frame type that it does not handle. A mid-block
   ``MSG_DATA_PROGRESS`` (``DATA``-type) frame must be handled before that
   raise.
2. **Acking the frame desyncs the stream.** The firmware is mid-block,
   waiting for nothing; on a Leonardo a stray buffered ``OK`` makes
   ``op_get_message`` return ``OP_MSG_ACK``, and ``_process_incoming_data``'s
   ``default: return false`` aborts the write with **no error frame at all**.
3. **``set_progress`` tears the bar down on a differing total.** The write
   bar starts at ``file_size``; ``0xE0`` carries the chip's ``mem_size``.
   ``set_progress(current, total)`` calls ``start(total)`` whenever they
   differ, and ``start()`` closes and re-creates the ``tqdm`` bar and zeroes
   ``current_step`` -- so every frame would rebuild the bar unless the write
   branch bypasses ``set_progress`` entirely.
4. **Two progress sources fight over one bar.** The chunk-handoff
   ``progress.update(len(data_chunk))`` measures bytes *sent*; ``0xE0``
   reports bytes *programmed*. Without a latch that stops the handoff once a
   frame has been seen, the bar jumps ahead at each chunk boundary and then
   visibly rewinds as the firmware's own frames catch up.

**No vacuous checks:** no test may pass on a value that is identical
whether or not the DATA branch exists. A write that aborts on the *first*
DATA frame would pass an assertion built only from values recorded *before*
that frame (e.g. "the first recorded position is 0" -- true because
``ClassProgressHandler.start()`` always records ``(0, total)`` first, with
or without any frame ever arriving; or "start() was called exactly once").
Tests 3, 4 and 5 therefore lead with (or fold in) an explicit ``ok is True``
check.

**Driver shape:** ``_drive_write_with_progress_frames`` drives a full,
otherwise-successful ``write_eprom()`` against ``w27c512`` through a fake
serial port, feeding a caller-supplied list of ``MSG_DATA_PROGRESS`` frames
**strictly between** ``MSG_OK_REQ_DATA`` and ``MSG_MAIN_DONE`` -- i.e.
inside the MAIN window, one batch of frames per chunk boundary.

The frames land inside the MAIN window, not in INIT/END, because the
firmware sends ``MSG_DATA_PROGRESS`` mid-block and ``_main_phase_send_data``
is the loop that must handle it.

WHY a ``progress_callback`` and not a real ``tqdm`` bar:
``ClassProgressHandler.start()`` only builds a real ``tqdm.tqdm`` object in
its ``else`` branch, taken when no callback is set -- passing one keeps
``pbar`` at ``None`` for the whole drive, so bar state is observable through
a plain Python list, with no terminal and no dependency on ``tqdm``'s own
internals.
"""

from __future__ import annotations

import struct

from firestarter.chip_resolver import resolve_chip
from firestarter.config import ConfigManager
from firestarter.database import EpromDatabase
from firestarter.eprom_operations import EpromOperator
from firestarter.messages import (
    MSG_DATA_PROGRESS,
    MSG_END_DONE,
    MSG_INIT_DONE,
    MSG_MAIN_DONE,
    MSG_OK_REQ_DATA,
)

from .conftest import build_frame, connect_via, fresh_serial_and_comm

# Real 27C part used throughout this module -- see the module docstring.
_REAL_27C_CHIP = "w27c512"
_CHIP_MEM_SIZE = 65536
# _calculate_buffer_size() returns this Uno-floor default whenever
# firmware_max_chunk is None -- which a fresh communicator always has. Every driver call in this module
# relies on this to compute how many chunks a given file_size needs.
_BUFFER_SIZE = 512


def _progress_frame(current: int, total: int) -> bytes:
    """Build a MSG_DATA_PROGRESS (0xE0) wire frame for (current, total).

    messages.py's catalog entry declares
    ``params=(("u32", "dec"), ("u32", "dec")), param_bytes=8`` -- two
    big-endian u32s -- and renders via the generic catalog-format path
    (codec.py) as ``"%lu/%lu" % (current, total)``, i.e.
    ``Response.message == f"{current}/{total}"``.
    """
    return build_frame(MSG_DATA_PROGRESS, struct.pack(">II", current, total))


def _drive_write_with_progress_frames(
    tmp_path,
    make_comm,
    fake_serial,
    *,
    file_size: int,
    chunk_progress_frames: list[list[tuple[int, int]]],
    address_str: str | None = None,
):
    """Drive a full, hardware-free write_eprom() against w27c512, feeding
    ``chunk_progress_frames[i]`` (a list of ``(current, total)`` pairs) as
    MSG_DATA_PROGRESS frames right after the i-th MSG_OK_REQ_DATA -- i.e.
    mid-block, inside the MAIN window (see module docstring for why there).

    ``len(chunk_progress_frames)`` MUST equal the number of chunks
    ``file_size`` needs against the Uno-floor 512-byte buffer -- asserted
    below as a check on this test module's OWN authoring, not a behaviour
    under test. After the last chunk's frames, MSG_MAIN_DONE is fed
    directly: the fake serial buffer is pre-loaded, so the firmware's real
    request-a-chunk-or-signal-done choice does not need to be modelled --
    only the response TYPES ``_main_phase_send_data`` branches on matter
    here.

    Returns ``(ok, positions, ack_count)``:
      ok        -- write_eprom()'s return value.
      positions -- every ``(current, total)`` the progress_callback
                   received, in call order (from
                   ``ClassProgressHandler.start()``, ``.update()`` and
                   ``_apply_write_progress()``).
      ack_count -- how many ``OK`` acks the host wrote to the port during
                   the drive (``SerialCommunicator.send_ack()`` writes the
                   two bytes ``b"OK"`` in one write; command frames and the
                   data chunks never equal them).
    """
    expected_chunks = -(-file_size // _BUFFER_SIZE)  # ceiling division
    assert len(chunk_progress_frames) == expected_chunks, (
        f"test authoring error: file_size={file_size} needs "
        f"{expected_chunks} chunk(s) against the {_BUFFER_SIZE}-byte Uno "
        f"floor, but chunk_progress_frames has {len(chunk_progress_frames)} entries"
    )

    input_file = tmp_path / f"progress_{file_size}_{id(fake_serial)}.bin"
    input_file.write_bytes(bytes(i % 256 for i in range(file_size)))

    fake_serial.feed(build_frame(MSG_INIT_DONE, b""))
    for frames in chunk_progress_frames:
        fake_serial.feed(build_frame(MSG_OK_REQ_DATA, b""))
        for current, total in frames:
            fake_serial.feed(_progress_frame(current, total))
    fake_serial.feed(build_frame(MSG_MAIN_DONE, b""))
    fake_serial.feed(build_frame(MSG_END_DONE, b""))

    positions: list[tuple[int, int]] = []

    def _record_progress(current, total):
        positions.append((current, total))

    db = EpromDatabase(skip_local_override=True)
    programmer_dict = resolve_chip(_REAL_27C_CHIP, db=db)

    operator = EpromOperator(ConfigManager(), progress_callback=_record_progress)
    with connect_via(make_comm):
        ok = operator.write_eprom(
            _REAL_27C_CHIP,
            programmer_dict,
            str(input_file),
            address_str=address_str,
        )

    return ok, positions, fake_serial.written.count(b"OK")


def _positions_only(positions: list[tuple[int, int]]) -> list[int]:
    """Extract just the recorded ``current`` values, in call order."""
    return [p[0] for p in positions]


def _is_monotonic_non_decreasing(values: list[int]) -> bool:
    return all(a <= b for a, b in zip(values, values[1:]))


def test_data_frame_in_main_phase_is_rendered(tmp_path, make_comm, fake_serial) -> None:
    """A mid-block MSG_DATA_PROGRESS frame is RENDERED, not raised on.

    ``_main_phase_send_data``'s loop raises ``EpromOperationError("Programmer
    did not request data chunk, got DATA: <message>")`` on a frame type that
    it does not handle. ``_run_state_machine`` catches that raise, and it
    surfaces HERE as ``ok is False`` (never a propagated exception). The DATA
    branch must sit *before* that raise so a mid-block frame is applied and
    the write completes successfully.
    """
    ok, positions, _ack_count = _drive_write_with_progress_frames(
        tmp_path,
        make_comm,
        fake_serial,
        file_size=4,
        chunk_progress_frames=[[(2048, _CHIP_MEM_SIZE)]],
    )

    assert ok is True, (
        "a mid-block MSG_DATA_PROGRESS frame must be rendered, not "
        "raised on -- pre-Task-2 this fails because the frame hits "
        '"Programmer did not request data chunk, got DATA", caught by '
        "_run_state_machine and surfaced here as ok=False"
    )
    assert any(p[0] == 2048 for p in positions), (
        "the recorded progress_callback positions must include "
        f"the frame's rendered current (2048); got {positions}"
    )


def test_progress_frame_is_not_acked(tmp_path, make_comm, fake_serial) -> None:
    """A mid-block progress frame must NEVER be acked.

    The firmware is mid-block, waiting for nothing -- an ack desyncs the
    stream. The failure mode is worse than a generic desync: on a Leonardo
    a stray buffered "OK" makes ``op_get_message`` return ``OP_MSG_ACK``,
    and ``_process_incoming_data``'s ``default: return false`` aborts the
    write with NO error frame at all. The write's INIT/END progress frames
    use ``ack_data=False`` for the same reason; the MAIN-phase write branch
    must do the same (and must not be routed through
    ``_handle_progress_response``, whose ``ack_data`` defaults to True).

    Proof shape: drive the SAME write twice -- once with zero mid-block
    frames, once with three -- and assert the count of ``OK`` acks the host
    wrote is IDENTICAL. A write that aborts on the first frame sends only the
    INIT-phase-start and MAIN-phase-start acks (2 total); a complete write
    sends all four phase-transition acks (INIT-start, MAIN-start, END-start,
    final: 4 total). Both drives complete, and neither a DATA frame's
    presence nor its absence adds or removes an ack, so the counts match.
    """
    ok_zero, _positions_zero, ack_count_zero = _drive_write_with_progress_frames(
        tmp_path,
        make_comm,
        fake_serial,
        file_size=4,
        chunk_progress_frames=[[]],
    )
    assert ok_zero is True, (
        "the zero-progress-frame control drive must itself "
        f"succeed (sanity check on the driver, not on the ack count); got ok={ok_zero}"
    )
    # Floor: the acks are counted by their bytes on the wire, so a change to
    # what an ack looks like must fail here, not compare 0 with 0 below.
    assert ack_count_zero == 4, (
        "a completed write acks INIT-start, MAIN-start, END-start and the "
        f"final frame; counted {ack_count_zero} OK acks on the wire"
    )

    serial2, comm2 = fresh_serial_and_comm()
    ok_frames, _positions_frames, ack_count_frames = _drive_write_with_progress_frames(
        tmp_path,
        comm2,
        serial2,
        file_size=4,
        chunk_progress_frames=[
            [(10, _CHIP_MEM_SIZE), (20, _CHIP_MEM_SIZE), (30, _CHIP_MEM_SIZE)]
        ],
    )

    assert ack_count_frames == ack_count_zero, (
        "the count of OK acks written with three mid-block "
        "progress frames present must equal the count with zero frames -- "
        f"a progress frame must never be acked; got {ack_count_frames} "
        f"(with frames, ok={ok_frames}) vs {ack_count_zero} (zero frames)"
    )
    assert ok_frames is True, (
        "a write with mid-block progress frames present must also "
        f"succeed; got ok={ok_frames}"
    )


def test_offset_write_bar_starts_at_zero(tmp_path, make_comm, fake_serial) -> None:
    """The offset arithmetic: MSG_DATA_PROGRESS carries an ABSOLUTE chip
    address, but the write bar's origin is the write's OWN start address
    (0 for a full-chip write, non-zero for an --address write) -- not 0 on
    the chip. Getting this wrong shows up as a bar that starts mid-way (or
    beyond 100%) on an --address write.

    Drives with ``address_str="0x1000"`` (4096) and feeds a frame whose
    ``current`` EQUALS that start address -- the rendered position must be
    0, not 4096 -- then a second frame 16 bytes further, which must render
    as 16.

    ``ok is True`` is asserted FIRST: on a write that aborts on the very
    first frame, any assertion based only on values recorded before that
    abort (e.g. "the very first recorded position is 0") would pass
    vacuously, because
    ``ClassProgressHandler.start()`` always records ``(0, total)`` first
    regardless of any frame ever arriving. Isolating the LAST two recorded
    positions (this drive's single chunk means exactly one handoff
    precedes the frames) is what actually exercises the offset arithmetic.
    """
    ok, positions, _ack_count = _drive_write_with_progress_frames(
        tmp_path,
        make_comm,
        fake_serial,
        file_size=4,
        chunk_progress_frames=[[(4096, _CHIP_MEM_SIZE), (4112, _CHIP_MEM_SIZE)]],
        address_str="0x1000",
    )

    assert ok is True, (
        "a write with mid-block progress frames at a "
        f"non-zero --address must still succeed; got ok={ok}"
    )
    assert positions[-2:] == [(0, 4), (16, 4)], (
        "an --address 0x1000 (4096) write fed frames at "
        "absolute addresses 4096 and 4112 must render positions 0 and 16 "
        "(absolute - start_addr), not the raw absolute addresses; got the "
        f"last two recorded positions: {positions[-2:]}"
    )


def test_differing_total_does_not_rebuild_the_bar(
    tmp_path, make_comm, fake_serial
) -> None:
    """``ClassProgressHandler.set_progress(current, total)`` calls
    ``self.start(total)`` whenever ``self.total_steps != total``, and
    ``start()`` CLOSES AND RE-CREATES the tqdm bar and zeroes
    ``current_step``. The write bar is started with ``file_size``; a
    MSG_DATA_PROGRESS frame carries the chip's ``mem_size``. For a short
    input file (as here) they differ, so a write branch that called
    ``set_progress`` for every frame would rebuild the bar on EVERY ONE of
    them. The write branch therefore does not call ``set_progress``, which
    the read and blank-check paths share.

    Drives an input file far shorter than the chip's 65536-byte
    memory-size, feeding three frames whose ``total`` values all differ
    from each other AND from ``file_size``, and asserts ``start()`` is
    invoked exactly ONCE for the whole write -- the initial
    ``progress.start(file_size)`` -- never once per frame and never once
    per distinct total. ``start()`` reports ``(0, total)`` through the
    progress_callback, so the recorded positions show each invocation: one
    ``(0, 8)`` record, and no total other than ``file_size``.

    ``ok is True`` is asserted IN THE SAME compound check as the start()
    count: a write that aborts on the very first frame also calls
    ``start()`` exactly once, so a bare "one start record" assertion would
    pass for the wrong reason (early abort, not correct routing).
    """
    ok, positions, _ack_count = _drive_write_with_progress_frames(
        tmp_path,
        make_comm,
        fake_serial,
        file_size=8,
        chunk_progress_frames=[
            [
                (100, 65536),
                (200, 70000),
                (300, 60000),
            ]
        ],
    )

    start_records = [p for p in positions if p[0] == 0]
    totals = {total for _, total in positions}
    assert ok is True and start_records == [(0, 8)] and totals == {8}, (
        "expected the write to succeed with "
        "ClassProgressHandler.start() invoked exactly once (the initial "
        "progress.start(8) call, recorded as (0, 8)) and every recorded "
        "total equal to file_size (8), despite three progress frames whose "
        "totals (65536, 70000, 60000) all differ from file_size and from "
        f"each other; got ok={ok}, positions={positions}"
    )


def test_bar_does_not_rewind_when_firmware_drives_it(
    tmp_path, make_comm, fake_serial
) -> None:
    """The handoff latch: the chunk-handoff ``progress.update(len(data_
    chunk))`` measures bytes SENT; a MSG_DATA_PROGRESS frame reports bytes
    PROGRAMMED -- two different things, and the handoff runs first.
    Without a latch, the SECOND chunk's handoff would jump the bar ahead of
    where the first chunk's own frames left it, and the second chunk's
    frames would then visibly rewind it back down (tqdm permits ``pbar.n``
    to move backward). A latch prevents this: once the first mid-block
    frame is applied, the handoff stops calling ``update()`` and the
    firmware drives the bar absolutely. The ``update()`` call must stay --
    see this test's sibling below, which proves a board that never delivers
    a frame must keep advancing via handoff alone.

    Drives a 600-byte file (two chunks against the 512-byte Uno-floor
    buffer: 512 + 88) with frames for BOTH chunks, chosen so an un-latched
    second handoff would be directly visible: chunk 1's frames (600, 650)
    leave ``current_step`` at 650; an un-latched chunk-2 handoff would add
    88 more (738) BEFORE chunk 2's own first frame (700) pulled it back
    down -- 738 -> 700 is a rewind, and 6 vs 7 recorded positions is a
    direct count of whether that handoff fired at all. ``ok is True`` is
    asserted first, for the reason given in Test 4's docstring.
    """
    ok, positions, _ack_count = _drive_write_with_progress_frames(
        tmp_path,
        make_comm,
        fake_serial,
        file_size=600,
        chunk_progress_frames=[
            [(600, _CHIP_MEM_SIZE), (650, _CHIP_MEM_SIZE)],
            [(700, _CHIP_MEM_SIZE), (750, _CHIP_MEM_SIZE)],
        ],
    )

    assert ok is True, (
        "a two-chunk write with mid-block progress "
        f"frames for both chunks must succeed; got ok={ok}"
    )
    assert len(positions) == 6, (
        "expected exactly 6 recorded positions (start + "
        "chunk-1 handoff + 2 chunk-1 frames + 2 chunk-2 frames) -- chunk "
        "2's OWN handoff must be SKIPPED once the latch engages from "
        f"chunk 1's first frame; got {len(positions)}: {positions}"
    )
    values = _positions_only(positions)
    assert _is_monotonic_non_decreasing(values), (
        "the recorded position sequence must never "
        "rewind once the firmware starts driving the bar -- an un-latched "
        "chunk-2 handoff would jump to 738 before chunk 2's own first "
        f"frame (700) pulled it back down; got {values}"
    )


def test_bar_still_advances_with_zero_progress_frames(
    tmp_path, make_comm, fake_serial
) -> None:
    """The non-vacuity guard, and the reason the latch must never simply
    DELETE the chunk-handoff ``update()`` call: a board that emits no
    mid-block MSG_DATA_PROGRESS frame at all (every uno/uno328pb write) must
    still get a bar that moves. This test exercises the handoff path alone.

    Drives the SAME 600-byte / two-chunk shape as this test's sibling
    above, but with zero progress frames for either chunk: the bar must
    still advance via handoff alone, in two visible steps.
    """
    ok, positions, _ack_count = _drive_write_with_progress_frames(
        tmp_path,
        make_comm,
        fake_serial,
        file_size=600,
        chunk_progress_frames=[[], []],
    )

    assert ok is True, f"the zero-progress-frame write must succeed; got ok={ok}"
    values = _positions_only(positions)
    assert values == [0, 512, 600], (
        "with no mid-block frames at all, the bar must "
        "still advance from chunk handoff alone (start=0, chunk 1's 512 "
        f"bytes, chunk 2's 88 more bytes = 600); got {values}"
    )
