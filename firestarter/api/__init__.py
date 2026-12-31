"""The Firestarter features as a Python library.

    from firestarter.api import Session

    session = Session("/dev/ttyACM0")
    info = session.identify()
    chip = session.chip("W27C512")
    data = session.read(chip, on_progress=print)
    outcome = session.verify(chip, data)
    result = session.write(chip, data, verify=True, on_notice=print)
    update = session.update_firmware(confirm=lambda question: False)

The CLI is a wrapper around this package; a desktop UI can be one too. Every
call returns a value or raises a typed exception (see `Session`). Nothing
reads stdin, and nothing is printed: the package logs what it does, and a
caller may show that log.
"""

from firestarter.api import checks
from firestarter.api.jumpers import (
    Header,
    HeaderPin,
    HeaderShape,
    JumperSettings,
    jumper_settings,
    revision_family,
)
from firestarter.api.log import LogLine, capture_log
from firestarter.api.operations import ChipOperations, OperationSupport, chip_operations
from firestarter.api.releases import (
    default_release_channel,
    install_needs_empty_socket,
    is_newer_firmware,
    newer_release,
)
from firestarter.api.session import FIRMWARE_BOARDS, Session, firmware_boards
from firestarter.api.types import (
    BANDGAP_NOMINAL_MV,
    R1_RANGE,
    R2_RANGE,
    REVISION_OVERRIDES,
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
from firestarter.api.voltage import RailTarget, rail_target
from firestarter.compare import CompareResult, MismatchRange
from firestarter.exceptions import (
    AmbiguousChipNameError,
    ChipNotFoundError,
    ChipNotImplementedError,
    EpromOperationError,
    EraseUnsupportedError,
    FirmwareFrameVersionError,
    FirmwareOutdatedError,
    FirmwareReleaseRefusedError,
    HardwareRevisionUnsupportedError,
    OperationCancelled,
    OperationFailedError,
    ProgrammerNotFoundError,
    RefusedError,
    SerialError,
    SupplyVoltageRefusedError,
)
from firestarter.firmware import FirmwareUpdate, ReleaseInfo
from firestarter.usb_boards import Target, list_targets

__all__ = [
    "AmbiguousChipNameError",
    "BANDGAP_NOMINAL_MV",
    "Calibration",
    "CalibrationChange",
    "Chip",
    "ChipIdResult",
    "ChipOperations",
    "ChipNotFoundError",
    "ChipNotImplementedError",
    "CompareOutcome",
    "CompareResult",
    "EpromOperationError",
    "EraseResult",
    "EraseUnsupportedError",
    "FIRMWARE_BOARDS",
    "FirmwareReleaseRefusedError",
    "FirmwareUpdate",
    "FirmwareFrameVersionError",
    "FirmwareOutdatedError",
    "HardwareConfig",
    "HardwareRevisionUnsupportedError",
    "Header",
    "HeaderPin",
    "HeaderShape",
    "JumperSettings",
    "LogLine",
    "MismatchRange",
    "Notice",
    "OperationCancelled",
    "OperationFailedError",
    "OperationSupport",
    "ProgrammerInfo",
    "ProgrammerNotFoundError",
    "Progress",
    "R1_RANGE",
    "R2_RANGE",
    "REVISION_OVERRIDES",
    "RailTarget",
    "RamTestResult",
    "RefusedError",
    "ReleaseInfo",
    "SerialError",
    "Session",
    "SupplyVoltageRefusedError",
    "Target",
    "VoltageSample",
    "WriteResult",
    "capture_log",
    "checks",
    "chip_operations",
    "default_release_channel",
    "firmware_boards",
    "install_needs_empty_socket",
    "is_newer_firmware",
    "jumper_settings",
    "list_boards",
    "newer_release",
    "rail_target",
    "revision_family",
]


def list_boards(include_loader: bool = False) -> list[Target]:
    """The boards on the USB bus that can be a programmer. Opens no port."""
    return list_targets(include_ports=True, include_loader=include_loader)
