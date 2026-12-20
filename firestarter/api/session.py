"""`Session`: the Firestarter features as Python calls.

Every method returns a value or raises; none returns False and logs the
reason. The checks the CLI makes are made here too (`firestarter.api.checks`).
The package still logs what it does (loggers "EpromOperator", "SerialComm",
"RURP" and others); a caller can show that log, but needs it for nothing.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from firestarter.api import checks
from firestarter.api._config import SessionConfig
from firestarter.api.types import (
    Chip,
    ChipIdResult,
    CompareOutcome,
    EraseResult,
    ProgrammerInfo,
    Progress,
)
from firestarter.chip_resolver import resolve_chip
from firestarter.compare import CompareResult, render_compare_lines
from firestarter.config import ConfigManager
from firestarter.database import EpromDatabase
from firestarter.eprom_operations import EpromOperator, build_flags
from firestarter.exceptions import OperationCancelled, OperationFailedError
from firestarter.hardware import HardwareManager

__all__ = ["Session"]

ProgressCallback = Callable[[Progress], None]
Address = int | str | None

_compare_log = logging.getLogger("EpromOperator")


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


def _flags(*, force: bool = False, blank_check: bool = True) -> int:
    return int(build_flags(blank_check, force, False, False))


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

    Errors:

    - `ChipNotFoundError`, `ChipNotImplementedError`, `RefusedError`: refused
      before the port opens.
    - `FirmwareOutdatedError` / `FirmwareFrameVersionError`,
      `HardwareRevisionUnsupportedError`: the programmer cannot do it.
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
    ) -> None:
        config = SessionConfig(ConfigManager(), port, persist_port)
        self._init(
            config=config,
            db=db or EpromDatabase(),
            operator=EpromOperator(config),
            hardware=HardwareManager(config),
            progress_bar=False,
        )

    def _init(
        self,
        *,
        config: ConfigManager,
        db: EpromDatabase,
        operator: EpromOperator,
        hardware: HardwareManager,
        progress_bar: bool,
    ) -> None:
        self.config = config
        self.db = db
        self.operator = operator
        self.hardware = hardware
        self._progress_bar = progress_bar

    @classmethod
    def from_parts(
        cls,
        *,
        config: ConfigManager,
        db: EpromDatabase,
        operator: EpromOperator,
        hardware: HardwareManager,
        progress_bar: bool = True,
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
            progress_bar=progress_bar,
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

    def chip(self, name: str, *, force: bool = False) -> Chip:
        """The chip `name`, checked for this shield.

        Raises `ChipNotFoundError` (or `AmbiguousChipNameError`, which names
        the qualified names) and `ChipNotImplementedError`. A chip with a
        VCC below 5 V is refused unless `force` is true.
        """
        data = resolve_chip(name, db=self.db, force=force)
        record = self.db.get_eprom(name) or {}
        return Chip(name=name, data=data, record=record)

    def _chip(self, chip: Chip | str, force: bool) -> Chip:
        return chip if isinstance(chip, Chip) else self.chip(chip, force=force)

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
        chip = self._chip(chip, force)
        checks.check_address_size(chip.name, _text(address), _text(size))
        self._hooks("read", on_progress, cancel)
        data = self.operator.read_eprom_bytes(
            chip.name,
            dict(chip.data),
            operation_flags=_flags(force=force),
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
        chip = self._chip(chip, force)
        checks.check_address_size(chip.name, _text(address), _text(size))
        self._hooks("read", on_progress, cancel)
        ok = self.operator.read_eprom(
            chip.name,
            dict(chip.data),
            path,
            operation_flags=_flags(force=force),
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
        chip = self._chip(chip, force)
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

        chip = self._chip(chip, force)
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
            operation_flags=_flags(force=force),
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
        chip = self._chip(chip, force)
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
            operation_flags=_flags(force=force),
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
        chip = self._chip(chip, force)
        data = checks.erase_chip_data(chip.name, chip.data, chip.record)
        self._hooks("erase", on_progress, cancel)
        ok = self.operator.erase_eprom(
            chip.name,
            data,
            operation_flags=_flags(force=force, blank_check=blank_check),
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
        chip = self._chip(chip, force)
        self._hooks("chip id", None, None)
        ok, value = self.operator.check_eprom_id(
            chip.name, dict(chip.data), operation_flags=_flags(force=force)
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
    def _keep(results: list[CompareResult]) -> Callable[[CompareResult], None]:
        """An `on_result` that keeps the result and logs it as the CLI did."""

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

    def _failure(self, operation: str, message: str) -> OperationFailedError:
        """The error for a failed operation, from what the operator recorded."""
        op = self.operator
        cause = getattr(op, "last_error", None)
        if isinstance(cause, BaseException):
            message = f"{message}: {cause}"
        error = OperationFailedError(
            message,
            cause=cause if isinstance(cause, BaseException) else None,
            firmware_error_code=getattr(op, "last_firmware_error_code", None),
            firmware_error_params=tuple(
                getattr(op, "last_firmware_error_params", ()) or ()
            ),
            operation=operation,
        )
        if error.cause is not None:
            error.__cause__ = error.cause
        return error
