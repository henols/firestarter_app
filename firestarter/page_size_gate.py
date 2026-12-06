"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Flash4 (protocol 0x05) page-size write-refusal policy.

The 0x05 write path commits a whole physical page at a time. A wrong page
size is not a degraded mode in either direction: too small and a second
page-write cycle erases the first; too large and the device's own load
window auto-commits mid-load, past the point the firmware polls. Only an
exact, database-sourced page size is safe, and there is no fallback value
that is ever safe to guess.

`require_page_size` accepts only a page size this protocol can actually
carry: a non-zero power of two no greater than 512, the same ceiling
`flash_5v_page_mask` enforces in `firestarter_fw/src/proms/flash_5v_page.cpp`.
A recorded value outside that set -- a non-power-of-two, or anything above
the ceiling -- is refused with the same fail-closed exception as an absent
page size, so a user database override that never passed the database
generator's validator cannot reach the firmware state machine and fail deep
instead of at this named, pre-serial refusal.

Like `flash4_erase_gate.py` and `jp5_gate.py`, this is a pure predicate over
its arguments: no transport I/O, no environment reads, no serial access --
an already-resolved wire dict is the whole input, which is what lets both
call sites run this before anything touches hardware. The one exception is
`require_page_alignment`, which performs a single filesystem size probe of
the payload path the operator named; that probe fails closed like
everything else in this module.

The polarity here is the deliberate OPPOSITE of `flash4_erase_gate.is_flash4`.
That gate fails open on absent evidence, because guessing wrong there merely
breaks availability. Here, guessing wrong risks silently destroying an
operator's chip, so absent or zero evidence about the page size is treated
as "not provably safe", never as "probably fine".

`FLASH4_PROTOCOL_ID` is imported from `flash4_erase_gate` rather than
re-declared, so the protocol-0x05 predicate stays single-sourced across both
gates.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from firestarter import command_frame as cf
from firestarter.address_parser import parse_address
from firestarter.exceptions import PageAlignmentError, PageSizeUnavailableError
from firestarter.flash4_erase_gate import FLASH4_PROTOCOL_ID

_WRITE_OPERATIONS = frozenset({"write"})

# The concrete accepted set, mirroring flash_5v_page_mask's non-zero,
# power-of-two, <= FLASH_5V_PAGE_SIZE_MAX (512) test. Named explicitly
# rather than recomputed, so a reader can compare it against the firmware's
# ceiling by eye.
_ACCEPTED_PAGE_SIZES: frozenset[int] = frozenset(
    {1, 2, 4, 8, 16, 32, 64, 128, 256, 512}
)

_REFUSAL_FORMAT = (
    "{chip_name}: no page size is recorded for this chip, and a protocol "
    "0x05 write is refused. A guessed page size can silently destroy data "
    "in either direction on this protocol."
)

_INVALID_PAGE_SIZE_FORMAT = (
    "{chip_name}: the recorded page size {page_size} is not one this "
    "protocol accepts, and a protocol 0x05 write is refused. The accepted "
    "page sizes are a power of two no greater than 512."
)

_ALIGNMENT_REFUSAL_FORMAT = (
    "{chip_name}: write refused -- page size is {page_size} bytes, start "
    "address is {start:#x}, and payload length is {length} bytes. Both the "
    "start address and the length must be a whole multiple of the page "
    "size, because a partial page write erases every byte of the touched "
    "page that was not sent."
)


def requires_page_size(programmer_data: Mapping[str, Any] | None) -> bool:
    """True when the wire dict's `algorithm` value is the flash4 protocol id.

    Keyed on `algorithm`, not on a capability flag: a flag-based predicate
    would also be clear for parts with no erase command at all, silently
    widening this refusal past the protocol-0x05 parts this phase examined.

    Returns False for a missing, `None`, or empty `programmer_data`.
    """
    if not programmer_data:
        return False
    return programmer_data.get("algorithm") == FLASH4_PROTOCOL_ID


def require_page_size(
    chip_name: str,
    programmer_data: Mapping[str, Any] | None,
    operation: str,
) -> None:
    """The fail-closed, pre-connect guard. Raises on refusal, returns on pass.

    Returns immediately when `operation` is not a write, and again when
    `programmer_data` does not describe a protocol 0x05 part. Otherwise
    raises `PageSizeUnavailableError` unless `programmer_data` carries a
    truthy page-size value under the wire key `command_frame.KEY_PAGE_SIZE`.

    This is the fail-CLOSED direction, the opposite of
    `flash4_erase_gate.is_flash4`'s documented fail-open polarity: absent
    evidence that a real page size exists means the part is not provably
    safe to write. A recorded value that is not a member of
    `_ACCEPTED_PAGE_SIZES` -- non-power-of-two, above the 512 ceiling, or a
    transport-saturated value -- is refused for the same reason: it is not
    provably safe, even though something was recorded.
    """
    if operation not in _WRITE_OPERATIONS:
        return
    if not requires_page_size(programmer_data):
        return
    page_size = (programmer_data or {}).get(cf.KEY_PAGE_SIZE)
    if not page_size:
        raise PageSizeUnavailableError(
            _REFUSAL_FORMAT.format(chip_name=chip_name.upper())
        )
    if page_size not in _ACCEPTED_PAGE_SIZES:
        raise PageSizeUnavailableError(
            _INVALID_PAGE_SIZE_FORMAT.format(
                chip_name=chip_name.upper(), page_size=page_size
            )
        )


def require_page_alignment(
    chip_name: str,
    programmer_data: Mapping[str, Any] | None,
    operation: str,
    address_str: str | None,
    input_file_path: str,
) -> None:
    """The fail-closed, pre-connect alignment guard. Raises on refusal,
    returns on pass.

    Returns immediately when `operation` is not a write, and again when
    `programmer_data` does not describe a protocol 0x05 part -- neither
    early return touches the filesystem. Otherwise resolves the page size,
    the start address, and the payload length, raising `PageAlignmentError`
    on any input it cannot resolve, and again unless both the start address
    and the payload length are a whole multiple of the page size. A zero
    payload length satisfies that second clause and is never refused --
    an empty payload drives no page cycle at all.
    """
    if operation not in _WRITE_OPERATIONS:
        return
    if not requires_page_size(programmer_data):
        return
    page_size = (programmer_data or {}).get(cf.KEY_PAGE_SIZE)
    if not page_size:
        raise PageAlignmentError(_REFUSAL_FORMAT.format(chip_name=chip_name.upper()))
    try:
        start = parse_address(address_str) or 0
    except ValueError as e:
        raise PageAlignmentError(
            f"{chip_name.upper()}: could not parse address {address_str!r}"
        ) from e
    try:
        length = os.path.getsize(input_file_path)
    except OSError as e:
        raise PageAlignmentError(
            f"{chip_name.upper()}: could not read payload file {input_file_path!r}: {e}"
        ) from e
    if start % page_size != 0 or length % page_size != 0:
        raise PageAlignmentError(
            _ALIGNMENT_REFUSAL_FORMAT.format(
                chip_name=chip_name.upper(),
                page_size=page_size,
                start=start,
                length=length,
            )
        )


def plan_aligned_region(
    start: int, length: int, page_size: int
) -> tuple[int, int, int, int]:
    """Plan the read-modify-write of an unaligned protocol 0x05 write.

    Returns `(aligned_start, aligned_end, head_len, tail_len)`:

    - `aligned_start` is `start` rounded down to a page boundary.
    - `aligned_end` is `start + length` rounded up to a page boundary.
    - `head_len` is the count of chip bytes before the payload that the
      write must keep (`start - aligned_start`).
    - `tail_len` is the count of chip bytes after the payload that the
      write must keep (`aligned_end - (start + length)`).

    A zero `length` returns an empty region, because it drives no page cycle.
    """
    if length == 0:
        return start, start, 0, 0
    aligned_start = start - start % page_size
    end = start + length
    aligned_end = end + (-end) % page_size
    return aligned_start, aligned_end, start - aligned_start, aligned_end - end
