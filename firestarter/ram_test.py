"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

RAM test (March C-) policy and result decoding.

The firmware runs the test (`CMD_RAM_TEST`, march.cpp) once for each data
background and stops at the first cell that does not hold the value written to
it. It reports that cell in `MSG_ERR_RAM_TEST`.

The test overwrites every cell, many times. On a non-volatile part
(battery-backed NVRAM, timekeeper RAM or FRAM) that destroys the stored data,
so the command says so before it runs. A chip that is not a RAM cannot be
tested: it is refused.

The failure is read from the decoded `MSG_ERR_RAM_TEST` parameters, never from
its rendered text.

Like `flash4_erase_gate.py`, this is a pure module: no I/O, no environment
reads, no serial access.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from firestarter.protocols import SRAM_PROTOCOL_IDS

# Every SRAM protocol. The firmware runs March C- on all four (configure_sram).
RAM_TEST_PROTOCOLS = SRAM_PROTOCOL_IDS

# March C-, one entry per element, as the firmware runs it (march.cpp).
MARCH_C_MINUS_ELEMENTS = (
    "up (w0)",
    "up (r0, w1)",
    "up (r1, w0)",
    "down (r0, w1)",
    "down (r1, w0)",
    "up (r0)",
)

# The data backgrounds, in the order the firmware runs them. The firmware's
# element index counts over all of them: background * 6 + element.
MARCH_BACKGROUNDS = (0x00, 0x55, 0x33, 0x0F)


@dataclass(frozen=True)
class RamTestFailure:
    """The first cell that failed: where, and what it read."""

    element: int
    address: int
    expected: int
    actual: int

    @property
    def bad_bits(self) -> int:
        return self.expected ^ self.actual


def refusal_reason(entry: Mapping[str, Any], chip_name: str) -> str | None:
    """Why `ram-test` cannot run on this database record, or None.

    `entry` is the full record from `EpromDatabase.get_eprom` (it carries
    `protocol-id`; the wire dict does not). Only a part that is not a RAM is
    refused.
    """
    name = chip_name.upper()
    if entry.get("protocol-id") not in RAM_TEST_PROTOCOLS:
        return f"{name} is not a RAM. The RAM test runs only on SRAM parts."
    return None


def is_non_volatile(entry: Mapping[str, Any]) -> bool:
    """True when the database record keeps its data without power."""
    return bool(entry.get("non-volatile"))


def failure_from_params(params: Sequence[Any]) -> RamTestFailure | None:
    """The decoded MSG_ERR_RAM_TEST parameters as a failure, or None.

    The catalog gives four: element, address, expected and the value read.
    """
    if len(params) != 4:
        return None
    element, address, expected, actual = params
    return RamTestFailure(
        element=element, address=address, expected=expected, actual=actual
    )


def describe_element(element: int) -> tuple[str, str]:
    """`('0x55 (2 of 4)', '2 of 6, up (r0, w1)')` for the firmware's 0-based
    element index, which counts over all backgrounds: background * 6 + step."""
    per_background = len(MARCH_C_MINUS_ELEMENTS)
    total = len(MARCH_BACKGROUNDS)
    background, step = divmod(element, per_background)
    if not 0 <= background < total:
        return "unknown", f"{element + 1} (not a March C- element)"
    return (
        f"0x{MARCH_BACKGROUNDS[background]:02X} ({background + 1} of {total})",
        f"{step + 1} of {per_background}, {MARCH_C_MINUS_ELEMENTS[step]}",
    )


def render_failure(chip_name: str, failure: RamTestFailure) -> str:
    """The FAIL report: which element, which address, which bits."""
    background, element = describe_element(failure.element)
    return "\n".join(
        [
            f"RAM test FAILED: {chip_name.upper()} (March C-)",
            f"  Background: {background}",
            f"  Element:    {element}",
            f"  Address:    0x{failure.address:06X}",
            f"  Expected:   0x{failure.expected:02X}",
            f"  Read:       0x{failure.actual:02X}",
            f"  Bad bits:   0x{failure.bad_bits:02X}",
        ]
    )
