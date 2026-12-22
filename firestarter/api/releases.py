"""Firmware release helpers for a caller that shows the releases and installs one.

`Session.releases()` lists the releases and `Session.update_firmware()` installs one. These
helpers answer the questions in between without a port or a network request: is a release newer
than the installed firmware, which release is the update, which channel is the default, and must
the ZIF socket be empty while the firmware is installed.
"""

from __future__ import annotations

from collections.abc import Iterable

from packaging.version import InvalidVersion, Version

from firestarter import usb_boards
from firestarter.channel import is_prerelease_build
from firestarter.firmware import ReleaseInfo

__all__ = [
    "default_release_channel",
    "install_needs_empty_socket",
    "is_newer_firmware",
    "newer_release",
]

# Boards whose serial lines (D0/D1) are also data-bus bits of the shield: a chip in the ZIF
# socket conflicts with the serial bootloader while avrdude flashes the board.
_SERIAL_ON_IO_BOARDS = frozenset({"uno", "uno328pb"})
# USB kinds that are flashed over native USB or HID, never over D0/D1.
_NATIVE_USB_KINDS = frozenset(
    {usb_boards.KIND_LEONARDO, usb_boards.KIND_FIRESTARTER, usb_boards.KIND_LOADER}
)


def _version(text: str | None) -> Version | None:
    try:
        return Version(text) if text else None
    except InvalidVersion:
        return None


def is_newer_firmware(version: str, current: str | None) -> bool:
    """Whether release `version` is newer than the installed `current` (PEP 440 order).

    True when nothing is installed (`current` None). False when either cannot be parsed.
    """
    new = _version(version)
    if new is None:
        return False
    if current is None:
        return True
    old = _version(current)
    return old is not None and new > old


def newer_release(
    current: str | None, releases: Iterable[ReleaseInfo], board: str | None = None
) -> ReleaseInfo | None:
    """The newest release newer than `current`, with a build for `board` (any board when None).

    None when there is none: the installed firmware is up to date for these releases.
    """
    best: ReleaseInfo | None = None
    best_version: Version | None = None
    for release in releases:
        if board is not None and board not in release["boards"]:
            continue
        version = _version(release["version"])
        if version is None or not is_newer_firmware(release["version"], current):
            continue
        if best_version is None or version > best_version:
            best, best_version = release, version
    return best


def default_release_channel() -> str:
    """The channel `Session.releases()` lists by default: "all" on a pre-release build of this
    package, "stable" on a stable build."""
    return "all" if is_prerelease_build() else "stable"


def install_needs_empty_socket(board: str | None, usb_kind: str | None = None) -> bool:
    """Whether the ZIF socket must be empty while the firmware of this board is installed.

    The Uno and the Uno 328PB board use D0/D1 both as the serial lines and as data-bus bits, so
    a chip in the socket conflicts with the flashing. `board` is the firmware board name; when no
    firmware identified the board, `usb_kind` (`Target.kind`) decides, and an unknown board is
    treated as an Uno.
    """
    if board is not None:
        return board in _SERIAL_ON_IO_BOARDS
    return usb_kind not in _NATIVE_USB_KINDS
