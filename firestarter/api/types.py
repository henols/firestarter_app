"""The values `firestarter.api` returns and passes to callbacks."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from firestarter.compare import CompareResult
from firestarter.constants import (
    CONFIG_R1_MAX,
    CONFIG_R1_MIN,
    CONFIG_R2_MAX,
    CONFIG_R2_MIN,
    FIXED_VREFINT_MV,
    REVISION_0,
    REVISION_1,
    REVISION_2_0,
    REVISION_2_1,
    REVISION_2_2,
    REVISION_2_3,
)
from firestarter.ram_test import RamTestFailure

__all__ = [
    "BANDGAP_NOMINAL_MV",
    "Calibration",
    "CalibrationChange",
    "Chip",
    "ChipIdResult",
    "CompareOutcome",
    "EraseResult",
    "HardwareConfig",
    "Notice",
    "Progress",
    "ProgrammerInfo",
    "RamTestResult",
    "VoltageSample",
    "WriteResult",
]

BANDGAP_NOMINAL_MV = 1100
"""The nominal bandgap reference of an AVR board, in mV."""

REVISION_OVERRIDES = {
    REVISION_0: "Rev 0",
    REVISION_1: "Rev 1",
    REVISION_2_0: "Rev 2.0",
    REVISION_2_1: "Rev 2.1",
    REVISION_2_2: "Rev 2.2",
    REVISION_2_3: "Rev 2.3",
}
"""The revision codes that `Session.set_hardware_config(revision=...)` stores, by name."""

R1_RANGE = (CONFIG_R1_MIN, CONFIG_R1_MAX)
"""The VPE divider R1 values the firmware accepts, in ohm (lowest, highest)."""

R2_RANGE = (CONFIG_R2_MIN, CONFIG_R2_MAX)
"""The VPE divider R2 values the firmware accepts, in ohm (lowest, highest)."""

_NO_OVERRIDE = 0xFF


@dataclass(frozen=True)
class Progress:
    """Progress of one operation. `done` and `total` are in bytes for a read,
    write, verify or blank check."""

    operation: str
    done: int
    total: int

    @property
    def fraction(self) -> float:
        """0.0 to 1.0. 0.0 when the total is not known."""
        return min(self.done / self.total, 1.0) if self.total else 0.0


@dataclass(frozen=True)
class Notice:
    """A message for the operator that is not the result: a warning, or a
    choice the host made for the operator. `level` is "info" or "warning".
    `code` names the message, so a caller can act on it without reading
    `text`."""

    level: str
    code: str
    text: str


@dataclass(frozen=True)
class Chip:
    """A chip from the database, checked for this shield.

    `data` is what the programmer gets; `record` is the full database row.
    """

    name: str
    data: Mapping[str, Any]
    record: Mapping[str, Any]

    @property
    def size(self) -> int:
        """The memory size in bytes."""
        return int(self.data.get("memory-size", 0))

    @property
    def pins(self) -> int:
        """The pin count."""
        return int(self.data.get("pin-count", 0))

    @property
    def manufacturer(self) -> str | None:
        """The manufacturer, if the database names one."""
        value = self.record.get("manufacturer")
        return str(value) if value else None

    @property
    def protocol(self) -> int:
        """The programming algorithm (protocol) id."""
        return int(self.data.get("algorithm", 0))


@dataclass(frozen=True)
class ProgrammerInfo:
    """What a programmer says about itself.

    `hardware` is the revision text as the firmware sends it, for example
    "Rev 2.1 (override), Detected HW: Rev 2.0-class". `revision` is the
    revision in use ("Rev 2.1"), `detected` the one the board measured when an
    override is set, and `override` whether an override is set. Each is None
    when the firmware did not send it.
    """

    port: str | None
    firmware_version: str | None
    board: str | None
    hardware: str | None
    revision: str | None
    detected: str | None
    override: bool

    @classmethod
    def from_identity(
        cls, port: str | None, identity: str | None, hardware: str | None
    ) -> ProgrammerInfo:
        """Build it from the `"<version>:<board>"` identity and the revision text."""
        version, _, board = (identity or "").partition(":")
        revision = detected = None
        override = False
        if hardware:
            in_use, sep, measured = hardware.partition(", Detected HW: ")
            override = bool(sep) or "(override)" in in_use
            revision = in_use.replace(" (override)", "").strip() or None
            detected = (measured.strip() or None) if sep else None
        return cls(
            port=port,
            firmware_version=version or None,
            board=board or None,
            hardware=hardware,
            revision=revision,
            detected=detected,
            override=override,
        )


@dataclass(frozen=True)
class CompareOutcome:
    """The result of a verify or blank check.

    `match` is true only when every byte of the region was compared and all
    were equal. `result` has the mismatch ranges and the counts.
    """

    match: bool
    result: CompareResult


@dataclass(frozen=True)
class ChipIdResult:
    """The result of a chip ID check.

    `expected` is the ID in the database. `detected` is the ID the chip sent,
    when the check failed and the firmware named it. `candidates` are the
    database rows with the detected ID.
    """

    match: bool
    expected: int | None
    detected: int | None
    candidates: list[Mapping[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class EraseResult:
    """The result of an erase. `blank` is the blank check after the erase,
    when one was asked for."""

    blank: CompareOutcome | None = None


@dataclass(frozen=True)
class WriteResult:
    """The result of a write that landed.

    `verify` is the read-back of the written region, when a verify was asked
    for. `sdp_unlock_skipped` is true when the write told the firmware to
    skip its SDP unlock, by request or by the host's own decision (a notice
    says why). The timings are display text, for example "1.2s, 53.3 KB/s".
    """

    verify: CompareOutcome | None = None
    sdp_unlock_skipped: bool = False
    timing: str | None = None
    verify_timing: str | None = None


@dataclass(frozen=True)
class RamTestResult:
    """The result of a RAM test that ran to the end.

    `failure` is the first bad cell when `passed` is false.
    """

    passed: bool
    size: int
    seconds: float
    failure: RamTestFailure | None = None


@dataclass(frozen=True)
class Calibration:
    """The stored calibration of the programmer.

    `r1` and `r2` are the VPE divider resistors in ohm. `bandgap_mv` is the
    stored reference. `bandgap_adc` is the raw bandgap count; it is 0 on a
    board that takes no calibration (the PY32 boards), which read against a
    fixed internal reference.
    """

    r1: int
    r2: int
    bandgap_mv: int
    bandgap_adc: int

    @property
    def calibratable(self) -> bool:
        """Whether the board takes a bandgap calibration."""
        return self.bandgap_adc != 0

    @property
    def reference_mv(self) -> int:
        """The reference the board reads its voltages against."""
        return self.bandgap_mv if self.calibratable else FIXED_VREFINT_MV

    @property
    def nominal(self) -> bool:
        """Whether the stored reference is the nominal 1100 mV."""
        return self.bandgap_mv == BANDGAP_NOMINAL_MV

    @property
    def uncalibrated_error(self) -> float:
        """How far the readings were off before this calibration: +0.02 means
        2 percent high, -0.02 means 2 percent low."""
        return BANDGAP_NOMINAL_MV / self.bandgap_mv - 1 if self.bandgap_mv else 0.0


@dataclass(frozen=True)
class HardwareConfig:
    """The configuration stored on the programmer.

    `revision_override` is the shield revision code that the operator set (a key of
    `REVISION_OVERRIDES`), or None when the board uses the revision it detects.
    `calibration` holds the VPE divider resistors and the voltage reference.
    """

    revision_override: int | None
    calibration: Calibration

    @classmethod
    def from_stored(cls, stored: Mapping[str, int]) -> HardwareConfig:
        """Build it from the values the board reports (`override` 0xFF is no override)."""
        override = stored["override"]
        return cls(
            revision_override=None if override == _NO_OVERRIDE else override,
            calibration=Calibration(
                r1=stored["r1"],
                r2=stored["r2"],
                bandgap_mv=stored["bandgap_mv"],
                bandgap_adc=stored["bandgap_adc"],
            ),
        )

    @property
    def revision_override_name(self) -> str | None:
        """The name of the override, for example "Rev 2.2", or None."""
        if self.revision_override is None:
            return None
        return REVISION_OVERRIDES.get(
            self.revision_override, f"Rev{self.revision_override}"
        )


@dataclass(frozen=True)
class CalibrationChange:
    """A calibration that was stored and read back.

    `before` is None when the earlier value could not be read.
    """

    before: Calibration | None
    after: Calibration | None
    bandgap_mv: int


@dataclass(frozen=True)
class VoltageSample:
    """One reading of the VPP or VPE rail, with the board's internal VCC."""

    rail: str
    mv: int
    vcc_mv: int
