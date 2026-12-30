"""`Session`: the Firestarter features as Python calls.

Every method returns a value or raises; none returns False and logs the
reason. The checks the CLI makes are made here too (`firestarter.api.checks`).
The package still logs what it does (loggers "EpromOperator", "SerialComm",
"RURP" and others); a caller can show that log, but needs it for nothing.
"""

from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from firestarter.api import checks
from firestarter.api._config import SessionConfig
from firestarter.api.releases import default_release_channel
from firestarter.api.types import (
    BANDGAP_NOMINAL_MV,
    Calibration,
    CalibrationChange,
    Chip,
    ChipIdResult,
    CompareOutcome,
    EraseResult,
    HardwareConfig,
    Notice,
    ProgrammerInfo,
    Progress,
    RamTestResult,
    VoltageSample,
    WriteResult,
)
from firestarter.channel import (
    PY32_BOARDS,
    available_boards,
    is_board_available,
    is_prerelease_build,
)
from firestarter.chip_resolver import resolve_chip
from firestarter.compare import CompareResult, render_compare_lines
from firestarter.config import ConfigManager
from firestarter.constants import SUPPLY_OVERRIDE_KEY
from firestarter.database import EpromDatabase
from firestarter.eprom_operations import EpromOperator, build_flags
from firestarter.exceptions import (
    OperationCancelled,
    OperationFailedError,
    RefusedError,
)
from firestarter.firmware import (
    FIRMWARE_VERSION_RE,
    FirmwareManager,
    FirmwareUpdate,
    ReleaseInfo,
)
from firestarter.fw_release_gate import require_installable_release
from firestarter.hardware import (
    HardwareManager,
    _config_value_refusal,
    bandgap_from_measured_vcc,
)
from firestarter.page_size_gate import require_page_size
from firestarter.usb_boards import Target

__all__ = ["Session"]

ProgressCallback = Callable[[Progress], None]
NoticeCallback = Callable[[Notice], None]
Address = int | str | None

_compare_log = logging.getLogger("EpromOperator")

FIRMWARE_BOARDS: tuple[str, ...] = ("uno", "uno328pb", "leonardo") + PY32_BOARDS
"""Every board a firmware is built for; `firmware_boards()` gives the ones
this build offers."""


def firmware_boards() -> list[str]:
    """The boards this build installs firmware on (a stable build leaves out
    the beta-only boards)."""
    return available_boards(FIRMWARE_BOARDS)


def _decline(_question: str) -> bool:
    """The default answer of a library call: no."""
    return False


def _app_version() -> str:
    import firestarter

    return str(firestarter.__version__)


_notice_log = logging.getLogger("Firestarter")


# The result when the operator gave a verdict but no compare result (an
# operator double in a test): nothing compared.
_NO_COMPARE = CompareResult(
    total=0,
    compared=0,
    compared_start=0,
    compared_end=-1,
    bad=0,
    ranges=[],
    extra_ranges=0,
    extra_bytes=0,
    aborted=False,
)


def _quiet(_done: int, _total: int) -> None:
    """A progress callback that shows nothing (no tqdm bar)."""


def _text(value: Address) -> str | None:
    """An address or size as the text the operator parses."""
    return None if value is None else str(value)


def _str_or_none(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _flags(
    *, force: bool = False, blank_check: bool = True, verbose: bool = False
) -> int:
    return int(build_flags(blank_check, force, False, verbose))


class Session:
    """One programmer (or the first one found) and the chip database.

    `port` names the serial port; only that port is used, and it is never
    saved. With no `port` the saved port is tried, then every candidate, and
    the port that answers is used for the rest of the session. It is saved
    to `config.json` only when `persist_port` is true.

    A session is not thread-safe: use it from one thread at a time. Two
    sessions on two ports can run in two threads.

    Every chip operation takes:

    - `force`: go on when the chip ID, VPP or VCC check fails (the CLI's
      `--force`).
    - `on_progress(Progress)`: called as the data moves.
    - `cancel`: a `threading.Event`. When it is set, the operation stops at
      the next progress step, the link is closed, and `OperationCancelled` is
      raised.

    With `verbose` every chip operation sets the firmware verbose flag, so the
    firmware sends its detail messages. They go to the package log; use
    `capture_log` to receive them.

    Errors:

    - `ChipNotFoundError`, `ChipNotImplementedError`, `RefusedError`: refused
      before the port opens.
    - `FirmwareOutdatedError` / `FirmwareFrameVersionError`,
      `HardwareRevisionUnsupportedError`: the programmer cannot do it.
    - `SupplyVoltageRefusedError`: the programmer's supply does not match
      the chip's VCC, and `force` is false.
    - `OperationFailedError`: the operation started and failed; `.cause` has
      the reason.
    - `OperationCancelled`.
    """

    def __init__(
        self,
        port: str | None = None,
        *,
        persist_port: bool = False,
        db: EpromDatabase | None = None,
        verbose: bool = False,
    ) -> None:
        config = SessionConfig(ConfigManager(), port, persist_port)
        self._init(
            config=config,
            db=db or EpromDatabase(),
            operator=EpromOperator(config),
            hardware=HardwareManager(config),
            firmware=FirmwareManager(config),
            progress_bar=False,
            verbose=verbose,
        )

    def _init(
        self,
        *,
        config: ConfigManager,
        db: EpromDatabase,
        operator: EpromOperator,
        hardware: HardwareManager,
        firmware: FirmwareManager | None,
        progress_bar: bool,
        verbose: bool = False,
    ) -> None:
        self.config = config
        self.verbose = verbose
        self.db = db
        self.operator = operator
        self.hardware = hardware
        self.firmware = firmware or FirmwareManager(config)
        self._progress_bar = progress_bar

    @classmethod
    def from_parts(
        cls,
        *,
        config: ConfigManager,
        db: EpromDatabase,
        operator: EpromOperator,
        hardware: HardwareManager,
        firmware: FirmwareManager | None = None,
        progress_bar: bool = True,
        verbose: bool = False,
    ) -> Session:
        """A session over parts the caller made (the CLI uses this).

        `progress_bar` shows a tqdm bar on stderr when no `on_progress` is
        given.
        """
        session = cls.__new__(cls)
        session._init(
            config=config,
            db=db,
            operator=operator,
            hardware=hardware,
            firmware=firmware,
            progress_bar=progress_bar,
            verbose=verbose,
        )
        return session

    @property
    def port(self) -> str | None:
        """The port of the session, when one is known."""
        value = self.config.get_value("port")
        return str(value) if value else None

    # --- Database -------------------------------------------------------

    def chips(self) -> list[dict[str, Any]]:
        """Every chip in the database, as list rows."""
        return list(self.db.get_eproms())

    def search(self, text: str) -> list[dict[str, Any]]:
        """The chips whose name contains `text`, as list rows."""
        return list(self.db.search_eprom(text))

    def chip(self, name: str) -> Chip:
        """The chip `name`, checked for this shield.

        Raises `ChipNotFoundError` (or `AmbiguousChipNameError`, which names
        the qualified names) and `ChipNotImplementedError`. The chip's VCC
        is compared with the programmer's supply when an operation starts
        (`SupplyVoltageRefusedError`), not here.
        """
        data = resolve_chip(name, db=self.db)
        record = self.db.get_eprom(name) or {}
        return Chip(name=name, data=data, record=record)

    def _chip(self, chip: Chip | str) -> Chip:
        return chip if isinstance(chip, Chip) else self.chip(chip)

    # --- Programmer -----------------------------------------------------

    def identify(self) -> ProgrammerInfo:
        """Ask the programmer for its firmware and hardware.

        A read-only query: no programming voltage, no bus lines. Raises
        `ProgrammerNotFoundError` when no Firestarter firmware answers,
        `FirmwareOutdatedError` for a firmware too old for this host, and
        `FirmwareFrameVersionError` (with `.firmware` and `.host`) for a
        firmware of another frame version, which can be newer than the host.
        """
        identity = self.hardware.identify_programmer()
        return ProgrammerInfo.from_identity(
            self.port, identity.fw_board_identity, identity.hw_revision
        )

    @contextmanager
    def connection(self) -> Iterator[None]:
        """Keep one link open for every chip operation in the block.

        Without it each operation connects and disconnects, which resets an
        Uno or a Leonardo.
        """
        with self.operator.lease():
            yield

    # --- Chip operations --------------------------------------------------

    def read(
        self,
        chip: Chip | str,
        *,
        address: Address = None,
        size: Address = None,
        force: bool = False,
        on_progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> bytes:
        """Read the chip, or the `size` bytes from `address`."""
        chip = self._chip(chip)
        checks.check_address_size(chip.name, _text(address), _text(size))
        self._hooks("read", on_progress, cancel)
        data = self.operator.read_eprom_bytes(
            chip.name,
            dict(chip.data),
            operation_flags=_flags(force=force, verbose=self.verbose),
            address_str=_text(address),
            size_str=_text(size),
        )
        if data is None:
            raise self._failure("read", f"Read of {chip.name.upper()} failed")
        return data

    def read_to_file(
        self,
        chip: Chip | str,
        path: str | None,
        *,
        address: Address = None,
        size: Address = None,
        force: bool = False,
        on_progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> None:
        """Read the chip into the file `path`.

        With no `path` the file is `<CHIP>.bin` (or `<CHIP>-n.bin`) in the
        current folder. A failed read leaves no generated file.
        """
        chip = self._chip(chip)
        checks.check_address_size(chip.name, _text(address), _text(size))
        self._hooks("read", on_progress, cancel)
        ok = self.operator.read_eprom(
            chip.name,
            dict(chip.data),
            path,
            operation_flags=_flags(force=force, verbose=self.verbose),
            address_str=_text(address),
            size_str=_text(size),
        )
        if not ok:
            raise self._failure("read", f"Read of {chip.name.upper()} failed")

    def verify(
        self,
        chip: Chip | str,
        data: bytes,
        *,
        address: Address = None,
        size: Address = None,
        full: bool = False,
        force: bool = False,
        on_progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> CompareOutcome:
        """Compare `data` with the chip from `address`.

        Without `size` the region is `len(data)`. Without `full` the read
        stops at the first difference; with it, every range is found.
        """
        chip = self._chip(chip)
        checks.check_region(
            chip.name,
            chip.data,
            _text(address),
            _text(size),
            has_input=True,
            input_length=len(data),
        )
        return self._verify(
            chip, None, data, address, size, full, force, on_progress, cancel
        )

    def verify_file(
        self,
        chip: Chip | str,
        path: str,
        *,
        address: Address = None,
        size: Address = None,
        full: bool = False,
        force: bool = False,
        on_progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> CompareOutcome:
        """`verify` with the data in the file `path`."""
        import os

        chip = self._chip(chip)
        try:
            length: int | None = os.path.getsize(path)
        except OSError:
            length = None
        checks.check_region(
            chip.name,
            chip.data,
            _text(address),
            _text(size),
            has_input=True,
            input_length=length,
        )
        return self._verify(
            chip, path, None, address, size, full, force, on_progress, cancel
        )

    def _verify(
        self,
        chip: Chip,
        path: str | None,
        data: bytes | None,
        address: Address,
        size: Address,
        full: bool,
        force: bool,
        on_progress: ProgressCallback | None,
        cancel: threading.Event | None,
    ) -> CompareOutcome:
        self._hooks("verify", on_progress, cancel)
        results: list[CompareResult] = []
        verdict = self.operator.verify_eprom(
            chip.name,
            dict(chip.data),
            path,
            operation_flags=_flags(force=force, verbose=self.verbose),
            address_str=_text(address),
            size_str=_text(size),
            full=full,
            on_result=self._keep(results),
            expected_data=data,
        )
        return self._outcome(
            verdict, results, "verify", f"Verify of {chip.name.upper()}"
        )

    def blank_check(
        self,
        chip: Chip | str,
        *,
        address: Address = None,
        size: Address = None,
        full: bool = False,
        force: bool = False,
        on_progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> CompareOutcome:
        """Check that the chip, or the region, is blank (all 0xFF).

        Without `size` the region runs from `address` to the end of the chip.
        An SRAM or FRAM has no blank state: `OperationFailedError`.
        """
        chip = self._chip(chip)
        checks.check_region(chip.name, chip.data, _text(address), _text(size))
        return self._blank(chip, address, size, full, force, on_progress, cancel)

    def _blank(
        self,
        chip: Chip,
        address: Address,
        size: Address,
        full: bool,
        force: bool,
        on_progress: ProgressCallback | None,
        cancel: threading.Event | None,
    ) -> CompareOutcome:
        self._hooks("blank check", on_progress, cancel)
        results: list[CompareResult] = []
        verdict = self.operator.check_eprom_blank(
            chip.name,
            dict(chip.data),
            operation_flags=_flags(force=force, verbose=self.verbose),
            address_str=_text(address),
            size_str=_text(size),
            full=full,
            on_result=self._keep(results),
        )
        return self._outcome(
            verdict, results, "blank check", f"Blank check of {chip.name.upper()}"
        )

    def erase(
        self,
        chip: Chip | str,
        *,
        sector: Address = None,
        blank_check: bool = False,
        force: bool = False,
        on_progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> EraseResult:
        """Erase the chip, or the sector at `sector`.

        With `blank_check` the whole chip is checked after the erase; that
        cannot follow a sector erase (`RefusedError`). A chip the shield
        cannot erase raises `EraseUnsupportedError`.
        """
        checks.check_erase_options(
            chip if isinstance(chip, str) else chip.name, _text(sector), blank_check
        )
        chip = self._chip(chip)
        data = checks.erase_chip_data(chip.name, chip.data, chip.record)
        self._hooks("erase", on_progress, cancel)
        ok = self.operator.erase_eprom(
            chip.name,
            data,
            operation_flags=_flags(
                force=force, blank_check=blank_check, verbose=self.verbose
            ),
            address_str=_text(sector),
        )
        if not ok:
            raise self._failure("erase", f"Erase of {chip.name.upper()} failed")
        if not blank_check:
            return EraseResult()
        # A second link: the erased part stays blank across the board reset.
        erased = Chip(name=chip.name, data=data, record=chip.record)
        return EraseResult(
            blank=self._blank(erased, None, None, False, force, on_progress, cancel)
        )

    def chip_id(self, chip: Chip | str, *, force: bool = False) -> ChipIdResult:
        """Read the chip ID and compare it with the database.

        On a mismatch `detected` is the ID the chip sent, and `candidates`
        the database rows with that ID.
        """
        chip = self._chip(chip)
        self._hooks("chip id", None, None)
        ok, value = self.operator.check_eprom_id(
            chip.name,
            dict(chip.data),
            operation_flags=_flags(force=force, verbose=self.verbose),
        )
        expected = chip.data.get("chip-id")
        if ok:
            return ChipIdResult(match=True, expected=expected, detected=value)
        if value is None:
            raise self._failure(
                "chip id", f"Chip ID check of {chip.name.upper()} failed"
            )
        candidates: list[Mapping[str, Any]] = [
            self.db.map_chip_record(ic, ic.get("manufacturer", "Unknown"))
            for ic in self.db.search_chip_id(value)
        ]
        return ChipIdResult(
            match=False, expected=expected, detected=value, candidates=candidates
        )

    def write(
        self,
        chip: Chip | str,
        data: bytes,
        **options: Any,
    ) -> WriteResult:
        """Write `data` to the chip. The options are those of `write_file`."""
        with tempfile.TemporaryDirectory(prefix="firestarter-") as folder:
            path = os.path.join(folder, "data.bin")
            with open(path, "wb") as f:
                f.write(data)
            return self.write_file(chip, path, **options)

    def write_file(
        self,
        chip: Chip | str,
        path: str,
        *,
        address: Address = None,
        verify: bool = False,
        full: bool = False,
        blank_check: bool = True,
        skip_erase: bool = False,
        skip_sdp_unlock: bool = False,
        vpe_as_vpp: bool = False,
        pulse_us: int | None = None,
        force: bool = False,
        on_progress: ProgressCallback | None = None,
        on_notice: NoticeCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> WriteResult:
        """Write the file `path` to the chip from `address`.

        - `verify`: read the written region back and compare it; the result
          is `WriteResult.verify`. `full` finds every mismatching range.
        - `skip_erase`: skip the erase before the write (an erasable chip
          that is not blank then keeps bits that cannot be written).
        - `skip_sdp_unlock`: on protocol 0x0D, skip the firmware's SDP
          unlock. The host sets it itself for a 0x0D part with no SDP, and
          gives a notice.
        - `pulse_us`: use this program-pulse width (1-65535 us) in place of
          the database's.
        - `on_notice(Notice)`: the choices and warnings the host has for the
          operator (without it they are logged).

        A failed write raises `OperationFailedError` with `operation`
        "write"; `.landed` is true when the data reached the chip (the
        firmware did not acknowledge the SDP opt-out). A read-back that
        could not run raises it with `operation` "verify".
        """
        checks.check_write_options(verify, full)
        chip = self._chip(chip)
        checks.check_pulse(pulse_us)
        self._notify(on_notice, checks.pulse_notice(chip.name, chip.data, pulse_us))
        skip_sdp, sdp_notice = checks.sdp_decision(chip.name, self.db, skip_sdp_unlock)
        self._notify(on_notice, sdp_notice)
        self._notify(
            on_notice, checks.skip_erase_notice(chip.name, chip.record, skip_erase)
        )
        require_page_size(chip.name, dict(chip.data), "write")
        if address is not None:
            try:
                length: int | None = os.path.getsize(path)
            except OSError:
                length = None
            checks.check_region(
                chip.name,
                chip.data,
                _text(address),
                None,
                has_input=True,
                input_length=length,
            )

        op = self.operator
        self._hooks("write", on_progress, cancel)
        ok = op.write_eprom(
            chip.name,
            dict(chip.data),
            path,
            address_str=_text(address),
            operation_flags=int(
                build_flags(
                    blank_check,
                    force,
                    vpe_as_vpp,
                    self.verbose,
                    skip_erase=skip_erase,
                    skip_sdp_unlock=skip_sdp,
                    # The read-back compares every byte, so the board's own
                    # final verify pass would only repeat it.
                    skip_final_verify=verify,
                )
            ),
            pulse_us=pulse_us or 0,
            suppress_verdict_line=verify,
        )
        if not ok:
            attempt = getattr(op, "last_write_attempt_verdict", None)
            raise self._failure(
                "write",
                f"Write to {chip.name.upper()} failed",
                landed=attempt == 0,
                transport=attempt == 2,
            )
        timing = _str_or_none(getattr(op, "last_write_timing", None))
        if not verify:
            return WriteResult(sdp_unlock_skipped=skip_sdp, timing=timing)

        self._hooks("verify", on_progress, cancel)
        results: list[CompareResult] = []
        verdict = op.verify_eprom(
            chip.name,
            dict(chip.data),
            path,
            address_str=_text(address),
            size_str=None,
            operation_flags=_flags(force=force, verbose=self.verbose),
            full=full,
            suppress_verdict_line=True,
            # The read-back uses the board the write used.
            preferred_port=getattr(op, "last_write_port", None),
            on_result=self._keep(results),
        )
        if verdict not in (0, 1):
            raise self._failure(
                "verify",
                f"Write to {chip.name.upper()} landed, but the read-back failed",
                landed=True,
            )
        return WriteResult(
            verify=CompareOutcome(
                match=verdict == 0, result=results[-1] if results else _NO_COMPARE
            ),
            sdp_unlock_skipped=skip_sdp,
            timing=timing,
            verify_timing=_str_or_none(getattr(op, "last_verify_timing", None)),
        )

    def ram_test(
        self,
        chip: Chip | str,
        *,
        force: bool = False,
        on_progress: ProgressCallback | None = None,
        on_notice: NoticeCallback | None = None,
        cancel: threading.Event | None = None,
    ) -> RamTestResult:
        """Test an SRAM with March C- (four data backgrounds).

        The test overwrites every cell; a non-volatile part gives a notice.
        A part that is not a RAM raises `RefusedError`. A test that cannot
        run to the end raises `OperationFailedError`. `force` runs the test
        when the programmer's supply does not match the chip's VCC.
        """
        chip = self._chip(chip)
        self._notify(on_notice, checks.check_ram_test(chip.name, chip.record))
        self._hooks("ram test", on_progress, cancel)
        start = time.time()
        data = dict(chip.data)
        if force:
            data[SUPPLY_OVERRIDE_KEY] = True
        passed, failure, reason = self.operator.ram_test(chip.name, data)
        seconds = time.time() - start
        if passed or failure is not None:
            return RamTestResult(
                passed=bool(passed), size=chip.size, seconds=seconds, failure=failure
            )
        raise self._failure(
            "ram test",
            f"RAM test did not complete: {reason or 'no response'}",
            append_cause=False,
        )

    # --- Hardware -------------------------------------------------------

    def set_hardware_config(
        self,
        *,
        revision: int | None = None,
        r1: int | None = None,
        r2: int | None = None,
    ) -> None:
        """Store a shield revision override and the VPE divider resistors.

        `revision` is the code: 0 = Rev 0, 1 = Rev 1, 2 = Rev 2.0,
        3 = Rev 2.1, 4 = Rev 2.2, 5 = Rev 2.3, -1 removes the override.
        `r1` and `r2` are in ohm. A value out of range raises `RefusedError`.
        """
        if revision is None and r1 is None and r2 is None:
            raise RefusedError("Give a revision, r1 or r2 to set.")
        refusal = _config_value_refusal(revision, r1, r2)
        if refusal:
            raise RefusedError(f"Hardware configuration refused: {refusal}")
        if not self.hardware.set_hardware_config(revision, r1, r2):
            raise self._failure(
                "config", "Hardware configuration failed", source=self.hardware
            )

    def hardware_config(self) -> HardwareConfig:
        """The configuration stored on the board: the revision override, the VPE
        divider resistors and the voltage reference. A read-only query."""
        value = self.hardware.read_hardware_config()
        if value is None:
            raise self._failure(
                "read configuration",
                "Could not read the hardware configuration from the programmer.",
                source=self.hardware,
                append_cause=False,
            )
        return HardwareConfig.from_stored(value)

    def calibration(self) -> Calibration:
        """The stored calibration: the divider resistors and the reference."""
        value = self.hardware.read_calibration()
        if value is None:
            raise self._failure(
                "read calibration",
                checks.CAL_READ_FAILED_TEXT,
                source=self.hardware,
                append_cause=False,
            )
        return Calibration(**value)

    def calibrate(self, vcc_v: float) -> CalibrationChange:
        """Calibrate the voltage readings from a multimeter reading of the 5V
        pin, in volts. The stored value is read back and compared.

        A board with no bandgap calibration, or a reading that does not fit
        this board, raises `RefusedError`.
        """
        checks.check_vcc_reading(vcc_v)
        before = self.calibration()
        if not before.calibratable:
            raise RefusedError(checks.NO_BANDGAP_CAL_TEXT)
        bandgap_mv = bandgap_from_measured_vcc(
            int(round(vcc_v * 1000)), before.bandgap_adc
        )
        if bandgap_mv is None:
            raise RefusedError(checks.CAL_OUT_OF_RANGE_TEXT)
        if not self.hardware.set_bandgap_mv(bandgap_mv):
            raise self._failure("calibrate", "Calibration failed", source=self.hardware)
        # Read it back over a new link: report what the board stored.
        stored = self.hardware.read_calibration()
        if stored is None:
            raise self._failure(
                "verify calibration",
                f"Sent {bandgap_mv} mV, but could not read the calibration back. "
                "Run 'firestarter cal' to check it.",
                source=self.hardware,
                append_cause=False,
            )
        after = Calibration(**stored)
        if after.bandgap_mv != bandgap_mv:
            raise OperationFailedError(
                f"Calibration not stored: the board reports {after.bandgap_mv} "
                f"mV, expected {bandgap_mv} mV.",
                operation="verify calibration",
            )
        return CalibrationChange(before=before, after=after, bandgap_mv=bandgap_mv)

    def reset_calibration(
        self, *, on_notice: NoticeCallback | None = None
    ) -> CalibrationChange:
        """Restore the nominal 1100 mV reference."""
        stored = self.hardware.read_calibration()
        before = Calibration(**stored) if stored is not None else None
        if before is not None and not before.calibratable:
            raise RefusedError(checks.NO_BANDGAP_CAL_TEXT)
        if before is not None:
            self._notify(
                on_notice,
                Notice(
                    "info",
                    "calibration-before",
                    f"Reference now: {before.bandgap_mv} mV",
                ),
            )
        self._notify(
            on_notice,
            Notice(
                "info",
                "calibration-reset",
                f"Restoring the nominal {BANDGAP_NOMINAL_MV} mV.",
            ),
        )
        if not self.hardware.set_bandgap_mv(BANDGAP_NOMINAL_MV):
            raise self._failure("calibrate", "Calibration failed", source=self.hardware)
        return CalibrationChange(
            before=before, after=None, bandgap_mv=BANDGAP_NOMINAL_MV
        )

    def read_voltage(
        self,
        rail: str,
        on_sample: Callable[[VoltageSample], None],
        *,
        cancel: threading.Event | None = None,
        timeout: float | None = None,
    ) -> None:
        """Read the "VPP" or "VPE" rail until `cancel` is set, `timeout`
        seconds pass, or the firmware ends the reading. The rail is on while
        it is read; adjust the potentiometer with no chip in the socket.
        """
        if rail not in ("VPP", "VPE"):
            raise ValueError(f"rail must be 'VPP' or 'VPE', not {rail!r}")
        ok = self.hardware.monitor_voltage(
            rail,
            lambda mv, vcc_mv: on_sample(VoltageSample(rail, mv, vcc_mv)),
            cancel=cancel.is_set if cancel is not None else None,
            timeout_seconds=timeout,
        )
        if not ok:
            raise self._failure(
                f"read {rail}", f"Reading {rail} failed", source=self.hardware
            )

    # --- Firmware -------------------------------------------------------

    def firmware_status(self) -> tuple[str | None, str | None, str | None]:
        """`(port, version, board)` of the firmware on the programmer.

        Unlike `identify`, this reads a firmware too old for this host too
        (it is what an update needs). All three are None when no Firestarter
        firmware answers. Raises `FirmwareFrameVersionError` for a firmware
        newer than this host.
        """
        port = self.config.get_value("port")
        restrict = True if self.config.is_transient("port") else None
        return self.firmware.check_current_firmware(
            preferred_port=port, restrict_to_port=restrict
        )

    def releases(
        self, *, board: str | None = None, channel: str | None = None
    ) -> list[ReleaseInfo]:
        """The firmware releases this host can install, newest first.

        Only the releases of this host's feature version (major.minor) are
        listed. `channel` is "stable", "pre" or "all"; the default is
        "stable" on a stable build and "all" on a pre-release build. `board`
        keeps the releases with a build for that board. Raises
        `OperationFailedError` when the release list cannot be read.
        """
        if channel is None:
            channel = default_release_channel()
        if channel not in ("stable", "pre", "all"):
            raise ValueError(f"channel must be stable, pre or all, not {channel!r}")
        found = self.firmware.list_releases(
            channel_filter=channel,  # type: ignore[arg-type]
            boards=firmware_boards(),
            app_version=_app_version(),
        )
        if found is None:
            raise OperationFailedError(
                "Could not list firmware releases: the release endpoint "
                "could not be read.",
                operation="list releases",
            )
        if board:
            found = [r for r in found if board in r["boards"]]
        return found

    def update_firmware(
        self,
        *,
        install: bool = False,
        force: bool = False,
        version: str | None = None,
        board: str | None = None,
        channel: str | None = None,
        avrdude_path: str | None = None,
        avrdude_config: str | None = None,
        confirm: Callable[[str], bool] | None = _decline,
        choose: (
            Callable[[str, list[Target], int | None], Target | None] | None
        ) = None,
    ) -> FirmwareUpdate:
        """Check the programmer's firmware against the releases, and install.

        - `install`: install the release when it is newer (or when no
          firmware answers). `force`: install it even when it is the same.
        - `version`: install this release (X.Y.Z, X.Y.ZbN or X.Y.ZrcN).
        - `board`: the board, when no firmware identifies it.
        - `confirm(question) -> bool` answers the questions ("Update now?",
          "Download avrdude?"). The default answers no, so nothing is
          installed without `install` or a `confirm` that says yes. None asks
          on the console (the CLI).
        - `choose(question, targets, default) -> Target | None` picks the
          board when several are attached and the session has no port.

        Returns what was done (`FirmwareUpdate.outcome`). Raises
        `FirmwareReleaseRefusedError` for a release this host must not
        install, `RefusedError` for a bad version or board, and
        `OperationFailedError` when the update fails. There is no progress
        and no cancel: an install must not be stopped.
        """
        if version is not None and not FIRMWARE_VERSION_RE.match(version):
            raise RefusedError(
                f"Invalid firmware version {version!r}. Expected X.Y.Z, "
                "X.Y.ZbN, or X.Y.ZrcN (e.g. 3.1.0, 3.1.0b2, 3.1.0rc1)."
            )
        if board is not None and (
            board not in FIRMWARE_BOARDS or not is_board_available(board)
        ):
            raise RefusedError(
                f"No firmware for board {board!r}. Boards: "
                f"{', '.join(firmware_boards())}."
            )
        app_version = _app_version()
        if version:
            # Judged before any port opens or any request is made.
            require_installable_release(app_version, version)
        if channel is None:
            channel = (
                "pinned" if version else ("pre" if is_prerelease_build() else "stable")
            )

        fm = self.firmware
        fm.confirm = confirm
        fm.choose = choose
        try:
            ok = fm.manage_firmware_update(
                install_flag=install,
                avrdude_path_override=avrdude_path,
                avrdude_config_override=avrdude_config,
                port_override=self.config.get_value("port"),
                board_override=board or "uno",
                flags=_flags(force=force, verbose=self.verbose),
                channel=channel,
                pinned_version=version,
                board_explicit=board is not None,
                app_version=app_version,
                auto_target=True,
            )
        finally:
            fm.confirm = None
            fm.choose = None
        result = getattr(fm, "last_update", None)
        if not isinstance(result, FirmwareUpdate):
            result = FirmwareUpdate(outcome="checked" if ok else "failed")
        if not ok or result.outcome == "failed":
            raise OperationFailedError(
                result.message or "The firmware update failed.",
                operation="firmware update",
            )
        return result

    # --- Helpers --------------------------------------------------------

    def _hooks(
        self,
        operation: str,
        on_progress: ProgressCallback | None,
        cancel: threading.Event | None,
    ) -> None:
        """Set the operator's progress callback for the next operation."""
        if cancel is not None and cancel.is_set():
            raise OperationCancelled(f"{operation} cancelled")
        if on_progress is None and cancel is None:
            self.operator.progress_callback = None if self._progress_bar else _quiet
            return

        def callback(done: int, total: int) -> None:
            if cancel is not None and cancel.is_set():
                raise OperationCancelled(f"{operation} cancelled")
            if on_progress is not None:
                on_progress(Progress(operation, done, total))

        self.operator.progress_callback = callback

    @staticmethod
    def _notify(on_notice: NoticeCallback | None, notice: Notice | None) -> None:
        """Give a notice to the caller, or log it when there is no callback."""
        if notice is None:
            return
        if on_notice is not None:
            on_notice(notice)
            return
        level = logging.WARNING if notice.level == "warning" else logging.INFO
        _notice_log.log(level, notice.text)

    @staticmethod
    def _keep(results: list[CompareResult]) -> Callable[[CompareResult], None]:
        """An `on_result` that keeps the result and logs its compare lines."""

        def keep(result: CompareResult) -> None:
            results.append(result)
            for line in render_compare_lines(result):
                _compare_log.info(line)

        return keep

    def _outcome(
        self, verdict: int, results: list[CompareResult], operation: str, what: str
    ) -> CompareOutcome:
        if verdict not in (0, 1):
            raise self._failure(operation, f"{what} failed")
        result = results[-1] if results else _NO_COMPARE
        return CompareOutcome(match=verdict == 0, result=result)

    def _failure(
        self,
        operation: str,
        message: str,
        *,
        source: object | None = None,
        append_cause: bool = True,
        **fields: Any,
    ) -> OperationFailedError:
        """The error for a failed operation, from what the operator (or
        `source`, the hardware manager) recorded."""
        op = self.operator if source is None else source
        cause = getattr(op, "last_error", None)
        if isinstance(cause, BaseException) and append_cause:
            message = f"{message}: {cause}"
        error = OperationFailedError(
            message,
            cause=cause if isinstance(cause, BaseException) else None,
            firmware_error_code=getattr(op, "last_firmware_error_code", None),
            firmware_error_params=tuple(
                getattr(op, "last_firmware_error_params", ()) or ()
            ),
            operation=operation,
            **fields,
        )
        if error.cause is not None:
            error.__cause__ = error.cause
        return error
