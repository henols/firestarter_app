"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Firmware Management Module
"""

import logging
import os
import re
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

import requests
from packaging.version import InvalidVersion, Version

# Add this line with the other imports
from rich.prompt import Confirm, IntPrompt

from firestarter import avrdude_fetch, usb_boards
from firestarter.avr_tool import (
    Avrdude,
    AvrdudeConfigNotFoundError,
    AvrdudeNotFoundError,
)
from firestarter.channel import beta_only_message, is_board_available
from firestarter.config import ConfigManager
from firestarter.constants import (
    COMMAND_FW_VERSION,
    FIRESTARTER_RELEASE_BY_TAG_URL,
    FIRESTARTER_RELEASE_URL,
    FIRESTARTER_RELEASES_URL,
    FLAG_FORCE,
)
from firestarter.exceptions import (
    FirmwareFrameVersionError,
    FirmwareOperationError,  # wired by the USB-HID install path
    FirmwareOutdatedError,
    ProgrammerNotFoundError,
    SerialError,
)
from firestarter.fw_release_gate import (
    feature_version,
    is_prerelease_version,
    matches_stable_cli,
    require_installable_release,
)
from firestarter.serial_comm import SerialCommunicator
from firestarter.timestamps import iso_text_to_cet

logger = logging.getLogger("Firmware")

# FIRMWARE_VERSION_RE validates consumer-side --firmware-version input.
# Superset of BETA_VERSION_RE (which validates publisher-side input).
# Accepts stable (X.Y.Z) and pre-release (X.Y.ZbN, X.Y.ZrcN) forms.
# Note: anchor with \Z (not $) — $ matches before a trailing \n in Python,
# letting "3.1.0\n" sneak through and corrupt the URL template downstream.
# Fixed 2026-05-20 after code review.
FIRMWARE_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+((b|rc)[0-9]+)?\Z")

# Used by _fetch_all_releases to follow pagination Link headers.
_LINK_NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"')


class ReleaseInfo(TypedDict):
    """Structured release entry returned by list_releases."""

    version: str  # tag_name from GitHub API
    tag: str  # raw tag_name (same as version for firmware releases)
    channel: str  # "stable" or "prerelease"
    published: str  # published_at as ISO 8601 in CET
    boards: list[str]  # the asked-for boards this release has a build for
    assets: dict[str, str]  # board -> browser_download_url of its build


@dataclass
class FirmwareUpdate:
    """What the last `manage_firmware_update` did.

    `outcome` is one of:

    - "installed": a firmware was installed.
    - "up-to-date": the board already runs the release; nothing installed.
    - "declined": an install was offered and the answer was no.
    - "available": a newer release exists, but this board must be put in
      its loader by hand first (`message` says how).
    - "checked": the versions were compared; nothing to do.
    - "failed": the update did not run; `message` says why when known (the
      log has the detail of an avrdude or HID failure).
    """

    outcome: str = "failed"
    current_version: str | None = None
    latest_version: str | None = None
    board: str | None = None
    port: str | None = None
    message: str | None = None


HOME_PATH = os.path.join(os.path.expanduser("~"), ".firestarter")

# ---------------------------------------------------------------------------
# Board → install method
#
# AVR boards are flashed by avrdude over their serial bootloader. Unknown boards
# default to avrdude so adding another AVR variant needs no change here.
#
# The MicroPetal Uno (board `micropetal`) has a PY32F071 and no avrdude
# support. Its ROM loader enumerates as a USB HID device when BOOT0 is high at
# reset, and firestarter/py32_hid_isp.py flashes it over that loader. It needs
# hidapi, no external binary.
# ---------------------------------------------------------------------------

FLASH_METHOD_AVRDUDE = "avrdude"
FLASH_METHOD_HID_ISP = "hid_isp"

_BOARD_FLASH_METHODS = {
    "uno": FLASH_METHOD_AVRDUDE,
    "uno328pb": FLASH_METHOD_AVRDUDE,
    "leonardo": FLASH_METHOD_AVRDUDE,
    "micropetal": FLASH_METHOD_HID_ISP,
}

# The former board name, which early MicroPetal pre-release images report.
_LEGACY_MICROPETAL_BOARD = "micropetal_uno"

# The last MicroPetal firmware without the 1200-baud ROM touch (fw #151). Only
# a later version gets the touch; an older one gets the BOOT jumper steps.
_LAST_FIRMWARE_WITHOUT_ROM_TOUCH = Version("3.3.2b5")

_OTHER_LOADER_ATTACHED = (
    "Another MicroPetal is already attached in its bootloader. Disconnect it "
    "and try again."
)


def has_rom_touch(firmware_version: str | None) -> bool:
    """True when this MicroPetal firmware version restarts in its ROM loader
    on the 1200-baud touch. False for an unknown or unparsable version."""
    try:
        return Version(firmware_version or "") > _LAST_FIRMWARE_WITHOUT_ROM_TOUCH
    except InvalidVersion:
        return False


# Methods that talk to the chip over USB directly and therefore need no serial
# port. A board sitting in its HID bootloader exposes no CDC port at all, so
# manage_firmware_update must not demand one.
_PORTLESS_FLASH_METHODS = frozenset({FLASH_METHOD_HID_ISP})


# accepted deviation, not a defect to fix.
#
# The milestone plan prescribed extracting a flasher-strategy class hierarchy
# (one strategy per install mechanism) when the first USB install path landed.
# What actually shipped is the small board -> method lookup above plus this
# `flash_method()` router. That is a deliberate, accepted deviation: it does
# the same dispatch job with far less new surface, and `_install_with_avrdude`
# below is left completely untouched — rewriting it into a strategy object is
# explicitly out of scope here (and for whatever lands next).
#
# The pending todo `avrdude-mcu-detection-fallback` is deliberately not folded
# into this router, precisely because it targets `_install_with_avrdude`, the
# frozen function this deviation protects.
def flash_method(board: str | None) -> str:
    """Return the install method for a board name (case-insensitive)."""
    return _BOARD_FLASH_METHODS.get((board or "").lower(), FLASH_METHOD_AVRDUDE)


# ---------------------------------------------------------------------------
# MCU detection for a blind install
#
# Probe order matters: the 328PB bootloader rejects the plain `arduino`
# protocol, so it goes first. The 1200-baud reset that a 32U4 probe triggers
# goes last, so it only runs on a port that answered neither probe before it.
# `-F` lets avrdude print the signature instead of aborting on a mismatch.
#
# The USB identity of the port (usb_boards.classify) picks a shorter probe
# list. A genuine Uno tries the 328P first, a Leonardo only the 32U4, and a
# USB-serial bridge never gets the 1200-baud reset. A port with Firestarter
# firmware (the MicroPetal Uno, a PY32) gets no probe: on firmware with the ROM
# touch the 1200-baud reset restarts it in its ROM loader. The signature is
# still the authority for the board.
# ---------------------------------------------------------------------------

_PROBE_328PB = ("atmega328pb", "urclock", 115200)
_PROBE_328P = ("atmega328p", "arduino", 115200)
_PROBE_32U4 = ("atmega32u4", "avr109", 57600)
_AVR_PROBES = (_PROBE_328PB, _PROBE_328P, _PROBE_32U4)
_PROBES_BY_KIND: dict[str | None, tuple[tuple[str, str, int], ...]] = {
    usb_boards.KIND_UNO: (_PROBE_328P, _PROBE_328PB),
    usb_boards.KIND_LEONARDO: (_PROBE_32U4,),
    usb_boards.KIND_SERIAL_BRIDGE: (_PROBE_328PB, _PROBE_328P),
    usb_boards.KIND_FIRESTARTER: (),
}
_AVR_SIGNATURE_BOARDS = {
    "1e9516": "uno328pb",
    "1e950f": "uno",
    "1e9587": "leonardo",
}
_AVR_PROBE_TIMEOUT_S = 8
# avrdude 7.x prints "Device signature = 0x1e950f"; avrdude 8.x prints
# "Device signature = 1E 95 0F (ATmega328P)", and only with -v.
_SIGNATURE_RE = re.compile(
    r"device signature\s*=\s*(?:0x([0-9a-f]{6})\b|([0-9a-f]{2}) ([0-9a-f]{2}) ([0-9a-f]{2})\b)",
    re.IGNORECASE,
)
# What avrdude reads when no bootloader answered: not an MCU signature.
_NO_SIGNATURE = ("000000", "ffffff")


def parse_signature(output: str) -> str | None:
    """Return the 6-digit lowercase hex signature in avrdude output, or None.

    avrdude prints a line for each retry; the last one is the result.
    """
    matches = list(_SIGNATURE_RE.finditer(output or ""))
    if not matches:
        return None
    signature = "".join(g for g in matches[-1].groups() if g).lower()
    return None if signature in _NO_SIGNATURE else signature


def detect_avr_board(
    port: str,
    avrdude_path: str | None = None,
    avrdude_config_path: str | None = None,
    kind: str | None = None,
) -> tuple[str, str, str] | None:
    """Read the MCU signature on `port` and return (board, signature, port).

    The returned port is where the board is after the probe: the reset of a
    Leonardo can bring its sketch back on another port.
    `kind` is the usb_boards.classify result of the port; it picks the probes.
    Returns None when no probe yields a signature or the signature is not one
    of the supported AVR boards. Never raises.
    """
    for partno, programmer_id, baud_rate in _PROBES_BY_KIND.get(kind, _AVR_PROBES):
        try:
            avrdude = Avrdude(
                partno=partno,
                programmer_id=programmer_id,
                baud_rate=baud_rate,
                port=port,
                avrdude_path=avrdude_path,
                avrdude_config_path=avrdude_config_path,
            )
            output, _ = avrdude.test_connection(
                ["-v", "-F"], timeout=_AVR_PROBE_TIMEOUT_S
            )
        except Exception as e:
            logger.debug(f"MCU probe {partno}/{programmer_id} failed: {e}")
            continue
        signature = parse_signature(output)
        if signature:
            board = _AVR_SIGNATURE_BOARDS.get(signature)
            if board:
                return board, signature, avrdude.port
            logger.debug(f"Unsupported MCU signature 0x{signature}")
            return None
    return None


def hid_isp_install_hint() -> str:
    """How to put a MicroPetal Uno in its loader and install."""
    from firestarter.py32_hid_isp import BOOTLOADER_HELP

    return f"{BOOTLOADER_HELP} Then run: firestarter fw -i"


def asset_candidates(board: str) -> list[str]:
    """Release-asset filenames to accept for a board, most preferred first.

    Every board — AVR and USB-HID alike — publishes `firestarter_<board>.hex`, so
    that is what a release lookup prefers. Intel HEX is also the safer of the two
    for a USB-HID write: it carries its own load address, which `load_image()`
    reads and the flash-envelope guard then validates, whereas a raw `.bin` can
    only be *assumed* to start at `FLASH_BASE`.

    USB-flashed boards (HID ISP) additionally accept a raw `.bin`, which is what a local CMake
    build produces alongside the hex, so a developer can flash an unreleased
    image without converting it.
    """
    if flash_method(board) in _PORTLESS_FLASH_METHODS:
        return [f"firestarter_{board}.hex", f"firestarter_{board}.bin"]
    return [f"firestarter_{board}.hex"]


def _asset_label(board: str) -> str:
    """Human-readable asset name(s) for log messages."""
    names = asset_candidates(board)
    return " or ".join(repr(name) for name in names)


def _pick_asset(assets: object, board: str) -> str | None:
    """Resolve the download URL of the first matching asset, else None."""
    if not isinstance(assets, list):
        return None
    by_name = {}
    for asset in assets:
        if isinstance(asset, dict):
            by_name[asset.get("name")] = asset.get("browser_download_url")
    for name in asset_candidates(board):
        url = by_name.get(name)
        if url:
            return url
    return None


def _endpoint_for_channel(
    channel: Literal["stable", "pre", "pinned"], version: str | None
) -> str:
    """Return the endpoint URL the given release channel resolves through."""
    if channel == "pre":
        return FIRESTARTER_RELEASES_URL
    if channel == "pinned" and version:
        return FIRESTARTER_RELEASE_BY_TAG_URL.format(tag=version)
    return FIRESTARTER_RELEASE_URL


class FirmwareManager:
    """
    Manages firmware-related operations for the EPROM programmer.
    This includes checking the current firmware version on the device,
    fetching information about the latest available release, comparing versions,
    downloading firmware files, and orchestrating the installation process
    using an Avrdude utility wrapper.
    """

    def __init__(self, config_manager: ConfigManager):
        self.config_manager = config_manager
        # firestarter.api: answer the questions with these in place of the
        # console. `confirm(question) -> bool`; `choose(question, targets,
        # default_index) -> Target | None`. None asks on the console (the CLI).
        self.confirm: Callable[[str], bool] | None = None
        self.choose: (
            Callable[
                [str, list[usb_boards.Target], int | None], usb_boards.Target | None
            ]
            | None
        ) = None
        self.last_update = FirmwareUpdate()

    def _can_ask(self) -> bool:
        """Whether a question can be answered: a callback, or a terminal."""
        return self.confirm is not None or sys.stdin.isatty()

    def _ask(self, question: str) -> bool:
        """A yes/no question, to the callback or the console (default no)."""
        if self.confirm is not None:
            return bool(self.confirm(question))
        return bool(Confirm.ask(question, default=False))

    def _fail(self, message: str) -> bool:
        """Log `message` as the reason the update failed, and return False."""
        logger.error(message)
        self.last_update.outcome = "failed"
        self.last_update.message = message
        return False

    def _done(self, outcome: str, message: str | None = None) -> bool:
        """Record how the update ended without a failure, and return True."""
        self.last_update.outcome = outcome
        self.last_update.message = message
        return True

    def check_current_firmware(
        self,
        preferred_port: str | None = None,
        flags: int = 0,
        restrict_to_port: bool | None = None,
    ) -> tuple[str | None, str | None, str | None]:
        """
        Checks the currently installed firmware version on the programmer.
        Returns: (port_name, current_version, board_name) or (None, None, None) on failure.

        ``restrict_to_port=True`` probes only ``preferred_port``: the operator
        chose that board. None lets ``find_and_connect`` decide.

        ``allow_outdated_firmware=True`` is passed deliberately and is the
        whole point of this method existing separately from every other
        connect. Outdated firmware is this path's SUBJECT, not an error
        condition: the version gate in ``_probe_port`` refuses firmware whose
        ack predates the CAP-02 identity tail, and applying that refusal here
        deadlocked the updater — `fw`, `fw --install` and `fw --force` all
        aborted before the update decision, on firmware whose version was
        sitting in the very next ack ("FW: <version>:<board>", parsed below).
        The waiver is scoped to the version refusals only; the shield-revision
        gate is untouched, and the chip-operation paths still refuse because
        they never pass this argument.
        """
        logger.info("Reading current firmware version...")
        command_dict = {"state": COMMAND_FW_VERSION}
        if flags:
            command_dict["flags"] = flags
        comm = None
        try:
            comm = SerialCommunicator.find_and_connect(
                command_dict,
                self.config_manager,
                preferred_port=preferred_port,
                allow_outdated_firmware=True,
                restrict_to_port=restrict_to_port,
            )
            # find_and_connect gets the initial OK from the programmer.
            # The firmware then executes the fw_version command and sends a second OK with the payload.
            is_ok, msg = comm.expect_ack()

            # Firmware emits the legacy text line "OK: FW: <version>:<board>".
            # _parse_response_line strips the "OK:" prefix, so the
            # payload reaching us here is "FW: <version>:<board>". Strip the
            # secondary "FW:" tag before splitting on the colons.
            payload = None
            if is_ok and msg:
                payload = msg[3:].lstrip() if msg.startswith("FW:") else msg

            if payload and ":" in payload:
                # Identity is "<version>:<board>[:<buf>[:<maxchunk>]]". Only the
                # version and board are user-facing / release-relevant; <buf> and
                # <maxchunk> are wire-negotiation fields that must
                # not leak into the printout or the firmware-release asset lookup
                # (firestarter_<board>.hex). Take only the first two fields.
                parts = payload.split(":")
                current_version = parts[0].strip()
                board_name = parts[1].strip()

                logger.info(
                    f"Current firmware version: {current_version}, for controller: {board_name} on port {comm.port_name}"
                )
                return comm.port_name, current_version, board_name
            else:
                logger.error(
                    f"Failed to read firmware version: Invalid response from programmer: '{msg}'"
                )
                return None, None, None
        except FirmwareFrameVersionError as e:
            if e.firmware >= e.host:
                raise
            # Firmware of an older frame version cannot answer this CLI's
            # version query, and no JSON resend reaches it. It can still be
            # replaced: avrdude talks to the bootloader. Return the port with
            # no identity, so manage_firmware_update takes its blind-install
            # path (--install or --force, with an explicit --board).
            logger.warning(f"{e} The current firmware version cannot be read.")
            return e.port, None, None
        except FirmwareOutdatedError:
            raise  # surface lockstep refuse to operator (do NOT swallow)
        except (ProgrammerNotFoundError, SerialError) as e:
            logger.error(f"Failed to read firmware version: {e}")
            return None, None, None
        finally:
            if comm:
                comm.disconnect()

    def fetch_latest_release_info(
        self, board: str = "uno"
    ) -> tuple[str | None, str | None]:
        """
        Fetches the latest firmware version and download URL for the specified board.
        Returns: (latest_version_str, download_url_str) or (None, None) on failure.

        Stable-only path; use fetch_release_info for general channel selection.
        """
        logger.debug(f"Fetching latest firmware release for board: {board}...")
        try:
            response = requests.get(FIRESTARTER_RELEASE_URL, timeout=10)
            response.raise_for_status()  # Raise an exception for HTTP errors
            release_data = response.json()
            latest_version = release_data.get("tag_name")
            download_url = _pick_asset(release_data.get("assets", []), board)

            if not latest_version or not download_url:
                logger.error(
                    f"Could not find firmware version or URL for board '{board}' in the latest release."
                )
                return None, None

            logger.debug(
                f"Latest firmware version for {board}: {latest_version}, URL: {download_url}"
            )
            return latest_version, download_url
        except requests.RequestException as e:
            logger.error(f"Failed to fetch latest firmware release information: {e}")
            return None, None

    def _compare_versions(
        self, current_version_str: str | None, latest_version_str: str | None
    ) -> bool:
        """Compares two version strings using PEP 440 ordering via packaging.version.Version.

        Returns True if current >= latest. Handles pre-release strings (e.g., '3.1.0b1',
        '3.1.0rc2', '2.0.7_dev') correctly. Returns False on unparseable input.
        """
        if not current_version_str or not latest_version_str:
            return False  # Cannot compare if one is missing
        try:
            return Version(current_version_str) >= Version(latest_version_str)
        except InvalidVersion:
            logger.warning(
                f"Could not parse version strings for comparison: '{current_version_str}', '{latest_version_str}'"
            )
            return False  # Treat as not up-to-date if parsing fails

    def _fetch_all_releases(self, max_pages: int = 2, per_page: int = 75) -> list:
        """Paginate GET /releases via Link: rel="next" headers. Cap at max_pages.

        Returns a flat list of all release dicts from all pages fetched.
        Logs INFO when the cap is hit so operators know truncation occurred.
        GitHub carries per_page into the rel="next" links.
        """
        url: str | None = f"{FIRESTARTER_RELEASES_URL}?per_page={per_page}"
        all_releases = []
        pages_fetched = 0

        while url and pages_fetched < max_pages:
            response = requests.get(url, timeout=10)
            response.raise_for_status()
            page_data = response.json()
            all_releases.extend(page_data)
            pages_fetched += 1

            # Follow Link: rel="next" header per GitHub pagination spec.
            link_header = response.headers.get("Link", "")
            match = _LINK_NEXT_RE.search(link_header)
            url = match.group(1) if match else None

        if url and pages_fetched >= max_pages:
            logger.info(
                f"Firmware release list capped at {max_pages} pages "
                f"({max_pages * per_page} releases). More releases may exist."
            )

        return all_releases

    def fetch_release_info(
        self,
        channel: Literal["stable", "pre", "pinned"] = "stable",
        version: str | None = None,
        board: str = "uno",
        app_version: str | None = None,
    ) -> tuple[str | None, str | None]:
        """Router: returns (resolved_version, download_url) or (None, None) on failure.

        channel='stable'  → for a stable app_version, the highest stable release on
                            its feature version (a stable CLI 3.2.x runs 3.2.y only);
                            otherwise delegates to fetch_latest_release_info.
        channel='pre'     → paginates /releases, takes the highest non-draft release by
                            PEP 440, stable or pre-release; falls back to stable if none.
        channel='pinned'  → fetches /releases/tags/{version} directly.
        """
        if channel == "stable":
            app_feature = feature_version(app_version)
            if is_prerelease_version(app_version) is False and app_feature:
                return self._fetch_matching_stable_release_info(app_feature, board)
            return self.fetch_latest_release_info(board=board)

        elif channel == "pinned":
            if not version:
                logger.error(
                    "fetch_release_info(channel='pinned') requires a version string."
                )
                return None, None
            url = FIRESTARTER_RELEASE_BY_TAG_URL.format(tag=version)
            try:
                response = requests.get(url, timeout=10)
                response.raise_for_status()
                release_data = response.json()
            except requests.RequestException as e:
                logger.error(
                    f"Failed to fetch firmware release for tag {version!r}: {e}"
                )
                return None, None

            download_url = _pick_asset(release_data.get("assets", []), board)
            if not download_url:
                logger.error(
                    f"Release {version!r} has no asset {_asset_label(board)} for board {board!r}."
                )
                return None, None
            return release_data.get("tag_name"), download_url

        elif channel == "pre":
            try:
                all_releases = self._fetch_all_releases()
            except requests.RequestException as e:
                logger.error(f"Failed to fetch releases for pre-release channel: {e}")
                return None, None

            # Every non-draft release, stable or pre-release, as `pip --pre`
            # does: a stable 3.2.2 must win over an older 3.1.1b2. Skip
            # unparseable tags.
            candidates = []
            for r in all_releases:
                if r.get("draft"):
                    continue
                tag = r.get("tag_name", "")
                try:
                    candidates.append((Version(tag), r))
                except InvalidVersion:
                    logger.warning(f"Skipping release with unparseable tag: {tag!r}")

            if not candidates:
                logger.info(
                    "No firmware release with a parseable tag — falling back to stable "
                    "(matches pip --pre semantics)."
                )
                return self.fetch_latest_release_info(board=board)

            # Sort descending by PEP 440 version, take highest.
            candidates.sort(key=lambda t: t[0], reverse=True)
            _, picked = candidates[0]

            download_url = _pick_asset(picked.get("assets", []), board)
            if not download_url:
                logger.error(
                    f"Pre-release {picked.get('tag_name')!r} has no asset "
                    f"{_asset_label(board)} for board {board!r}."
                )
                return None, None
            return picked.get("tag_name"), download_url

        else:
            logger.error(
                f"Unknown firmware channel {channel!r}; expected 'stable', 'pre', or 'pinned'."
            )
            return None, None

    def _fetch_matching_stable_release_info(
        self, app_feature: tuple[int, int], board: str
    ) -> tuple[str | None, str | None]:
        """The highest non-draft stable release whose feature version is app_feature."""
        line = f"{app_feature[0]}.{app_feature[1]}.x"
        try:
            all_releases = self._fetch_all_releases()
        except requests.RequestException as e:
            logger.error(f"Failed to fetch firmware releases: {e}")
            return None, None

        candidates = []
        for r in all_releases:
            if r.get("draft"):
                continue
            try:
                tag_version = Version(r.get("tag_name", ""))
            except InvalidVersion:
                continue
            if tag_version.is_prerelease:
                continue
            if (tag_version.major, tag_version.minor) == app_feature:
                candidates.append((tag_version, r))

        if not candidates:
            logger.error(f"No stable firmware release {line} was found.")
            return None, None

        _, picked = max(candidates, key=lambda t: t[0])
        download_url = _pick_asset(picked.get("assets", []), board)
        if not download_url:
            logger.error(
                f"Release {picked.get('tag_name')!r} has no asset "
                f"{_asset_label(board)} for board {board!r}."
            )
            return None, None
        return picked.get("tag_name"), download_url

    def list_releases(
        self,
        channel_filter: Literal["all", "pre", "stable"] = "all",
        boards: Sequence[str] = ("uno",),
        app_version: str | None = None,
    ) -> list[ReleaseInfo] | None:
        """Enumerate available firmware releases sorted by PEP 440 version descending.

        boards: the boards to look for. Each entry names the boards of this
        list that the release has a build for, in the order of this list.
        Omits draft releases and releases with a build for none of the boards.
        Omits releases whose tag_name cannot be parsed by packaging.version.Version.

        app_version: when given, keep only the releases on the same feature
        version (major, minor) as this CLI version. If app_version cannot be
        read, no release matches. None keeps every feature version.

        channel_filter='all'    → include stable + prerelease.
        channel_filter='pre'    → prerelease only.
        channel_filter='stable' → stable only.

        Returns a flat list of ReleaseInfo dicts (version, tag, channel,
        published, boards, assets), or `None` if the fetch itself did not succeed.
        `None` means the fetch did not succeed; `[]` means it succeeded and
        no release carried a board-matching asset — the two states are
        distinguishable and must never be conflated.
        """
        try:
            all_releases = self._fetch_all_releases()
        except requests.RequestException as e:
            logger.error(f"Failed to fetch releases for list: {e}")
            return None

        app_feature = feature_version(app_version) if app_version is not None else None
        out: list[ReleaseInfo] = []
        for r in all_releases:
            # Skip drafts.
            if r.get("draft"):
                continue

            is_pre = bool(r.get("prerelease"))

            # Apply channel filter.
            if channel_filter == "pre" and not is_pre:
                continue
            if channel_filter == "stable" and is_pre:
                continue

            # Skip unparseable tags.
            tag = r.get("tag_name", "")
            try:
                Version(tag)
            except InvalidVersion:
                logger.warning(f"Skipping release with unparseable tag: {tag!r}")
                continue

            # Skip a release on another feature version than this CLI.
            if app_version is not None and feature_version(tag) != app_feature:
                continue

            # Resolve the build of each board.
            assets: dict[str, str] = {}
            for board in boards:
                url = _pick_asset(r.get("assets", []), board)
                if url:
                    assets[board] = url
            if not assets:
                continue  # Silently omit releases with no build for the boards.

            out.append(
                ReleaseInfo(
                    version=tag,
                    tag=tag,
                    channel="prerelease" if is_pre else "stable",
                    published=iso_text_to_cet(r.get("published_at") or ""),
                    boards=list(assets),
                    assets=assets,
                )
            )

        out.sort(key=lambda entry: Version(entry["version"]), reverse=True)
        return out

    def _download_firmware_file(self, url: str) -> str | None:
        """Downloads firmware from the URL and saves it to a temporary local path."""
        logger.info(f"Downloading firmware from {url}...")
        start_time = time.time()
        try:
            response = requests.get(url, stream=True, timeout=30)
            response.raise_for_status()

            if not os.path.exists(HOME_PATH):
                os.makedirs(HOME_PATH)

            # Extract filename from URL or use a default
            filename = (
                url.split("/")[-1]
                if url.split("/")[-1]
                else "firestarter_downloaded.hex"
            )
            firmware_path = os.path.join(HOME_PATH, filename)

            with open(firmware_path, "wb") as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
            logger.info(
                f"Firmware downloaded to: {firmware_path} ({time.time() - start_time:.2f}s)"
            )
            return firmware_path
        except requests.RequestException as e:
            logger.error(f"Error downloading firmware: {e}")
            return None
        except OSError as e:
            logger.error(f"Error saving downloaded firmware: {e}")
            return None

    def _install_with_avrdude(
        self,
        hex_file_path: str,
        board: str,
        avrdude_path_override: str | None,
        avrdude_config_override: str | None,
        target_port: str | None,
        force: bool = False,
    ) -> bool:
        """Internal method to perform the Avrdude flashing process.

        `force` adds avrdude's `-F`, which skips the device-signature check,
        for example for a 328PB clone bootloader that reports a 328P signature.
        """
        start_time = time.time()

        partno, programmer_id, baud_rate = (
            "atmega328p",
            "arduino",
            115200,
        )  # Defaults for uno
        if board.lower() == "leonardo":
            partno, programmer_id, baud_rate = ("atmega32u4", "avr109", 57600)
        elif board.lower() == "uno328pb":
            # ATmega328PB signature 0x1E 0x95 0x16 differs
            # from 328P's 0x1E 0x95 0x0F -- partno must be "atmega328pb" exactly,
            # else avrdude aborts on signature mismatch. programmer_id "urclock"
            # matches MiniCore's stock Urclock bootloader on operator's 328PB-Uno
            # (bench-validated 2026-05-21 — "arduino" was the initial guess from
            # an earlier design note, but the bootloader rejected it; this is the
            # documented 1-line contingency swap).
            partno, programmer_id, baud_rate = ("atmega328pb", "urclock", 115200)

        # Determine port: use target_port if provided, else try saved port, else scan.
        # This logic might be better in SerialCommunicator._list_potential_ports if generalized.
        ports_to_try = []
        if target_port:
            ports_to_try.append(target_port)
        else:
            saved_port = self.config_manager.get_value("port")
            if saved_port:
                ports_to_try.append(saved_port)
            # Add scanned ports if no specific/saved port works
            # This part is tricky as avrdude needs a specific port.
            # For now, let's assume if target_port is None, we use the saved port or fail.
            # A more robust solution would involve listing ports and trying.
            # The original code iterated `find_comports()`.
            # For simplicity here, we'll prioritize `target_port` then configured port.
            # If neither, this will likely fail unless Avrdude can auto-detect (unlikely for all setups).
            # Let's assume `target_port` will be the one identified by `check_current_firmware` if not overridden.

        if (
            not ports_to_try and not target_port
        ):  # If target_port was None and no saved port
            logger.error(
                "No specific port provided for Avrdude and no port saved in config. Please specify a port."
            )
            # Could attempt to list ports here, but Avrdude needs one.
            # For now, require a port to be known.
            # The `firmware_check` in original code returned the port.
            # The calling method `manage_firmware_update` should pass this port.
            if (
                not target_port
            ):  # This check is redundant if the logic above is followed.
                logger.error("Target port for Avrdude is unknown.")
                return False
            ports_to_try.append(target_port)  # Should be set by caller

        avrdude_path = avrdude_path_override or self.config_manager.get_value(
            "avrdude-path"
        )
        avrdude_config_path = avrdude_config_override or self.config_manager.get_value(
            "avrdude-config-path"
        )

        for port_to_flash in ports_to_try:  # Usually, this will be a single port.
            logger.info(
                f"Attempting to flash firmware to {board} on port {port_to_flash} using Avrdude..."
            )
            try:
                avrdude = Avrdude(
                    partno=partno,
                    programmer_id=programmer_id,
                    baud_rate=baud_rate,
                    port=port_to_flash,
                    avrdude_path=avrdude_path,
                    avrdude_config_path=avrdude_config_path,
                    verbose=logger.isEnabledFor(logging.DEBUG),
                )

                stderr_output, return_code = avrdude.flash_firmware(
                    hex_file_path, extra_flags=["-F"] if force else None
                )
                if return_code == 0:
                    logger.info(
                        f"Firmware successfully updated on {port_to_flash} ({time.time() - start_time:.2f}s)"
                    )
                    # Save the successful port — via remember_port, so a typed
                    # --port is not promoted into the saved config.
                    self.config_manager.remember_port(port_to_flash)
                    if (
                        avrdude_path_override is None
                    ):  # Only save if not overridden by user for this run
                        self.config_manager.set_value("avrdude-path", avrdude.command)
                    if avrdude_config_override is None and avrdude.config:
                        self.config_manager.set_value(
                            "avrdude-config-path", str(avrdude.config.absolute())
                        )
                    return True
                else:
                    logger.error(
                        f"Firmware update failed on port {port_to_flash}. Avrdude stderr:"
                    )
                    for line in stderr_output.splitlines():
                        logger.error(f"  {line}")
            except (AvrdudeNotFoundError, AvrdudeConfigNotFoundError) as e:
                logger.error(f"Avrdude setup error for port {port_to_flash}: {e}")
            except (
                Exception
            ) as e:  # Catch other potential errors from Avrdude instantiation/execution
                logger.error(
                    f"An unexpected error occurred with Avrdude on port {port_to_flash}: {e}"
                )

        logger.error("Firmware installation failed on all attempted ports.")
        return False

    def _install_with_hid_isp(
        self, image_path: str, board: str, touch_port: str | None = None
    ) -> bool:
        """Install firmware through the PY32 ROM USB-HID ISP loader.

        The board must be in its loader: the BOOT jumper was fitted at
        power-up, or `touch_port` names a port whose firmware identified
        itself as this board, and the ROM touch restarts it in the loader.
        The complete flash is saved to ~/.firestarter/backups
        before anything is erased. The saved configuration at the top of the
        flash and the option bytes are kept.
        """
        # Channel gate at the choke point: library callers never pass through
        # Click.
        if not is_board_available(board):
            raise FirmwareOperationError(beta_only_message(board))

        from firestarter import py32_hid_isp
        from firestarter.py32_hid_isp import HidIspError, Py32HidIspFlasher
        from firestarter.py32_image import ImageError

        backup_dir = os.path.join(HOME_PATH, "backups")
        backup_path: list[str] = []

        def save_backup(flash: bytes) -> None:
            # The flasher calls this before the erase, so a failure here means
            # nothing was erased. Only this failure may say so.
            stamp = time.strftime("%Y%m%d-%H%M%S")
            serial = flasher.serial or "unknown"
            path = os.path.join(backup_dir, f"{board}-{serial}-{stamp}.bin")
            try:
                os.makedirs(backup_dir, exist_ok=True)
                with open(path, "wb") as handle:
                    handle.write(flash)
            except OSError as e:
                raise FirmwareOperationError(
                    f"Could not save the flash backup, nothing was erased: {e}"
                ) from e
            backup_path.append(path)
            logger.debug(f"Saved the current flash to {path}")

        touched = False
        flasher = Py32HidIspFlasher()
        try:
            if touch_port:
                if py32_hid_isp.loader_present():
                    raise FirmwareOperationError(_OTHER_LOADER_ATTACHED)
                # Check the image first: after the touch the board stays in its
                # loader until an install (or a replug) starts the firmware.
                py32_hid_isp.check_image(image_path)
                logger.debug(f"ROM touch on {touch_port}")
                if not py32_hid_isp.request_loader(touch_port):
                    raise FirmwareOperationError(
                        f"The MicroPetal on {touch_port} did not start its "
                        f"bootloader. {hid_isp_install_hint()}"
                    )
                touched = True
            logger.info(f"Installing firmware on {board}...")
            result = flasher.flash(image_path, backup=save_backup)
        except (HidIspError, ImageError) as e:
            if backup_path:
                logger.error(
                    f"The flash from before the install is in {backup_path[0]}"
                )
            raise FirmwareOperationError(str(e)) from e
        except OSError as e:
            # Device and backup failures arrive as their own errors, and the
            # touch never raises. An OSError here comes from reading the
            # image, before any USB I/O.
            raise FirmwareOperationError(
                f"Could not read the firmware image {image_path}: {e}"
            ) from e

        kept = "kept" if result.config_restored else "none to keep"
        logger.debug(
            f"{result.image_bytes} bytes written, saved configuration: {kept}."
        )
        logger.info(f"Firmware installed and verified ({result.elapsed_s:.1f} s).")
        app_back = py32_hid_isp.wait_for_app()
        if not touched and app_back:
            # The loader started the new firmware. With the jumper fitted, the
            # next power-up starts the loader again.
            logger.info(
                "The programmer restarted with the new firmware. If the BOOT "
                "jumper is fitted, remove it before the next power-up."
            )
        elif not touched:
            logger.info("Disconnect USB, remove the BOOT jumper and reconnect.")
        elif app_back:
            logger.info("The programmer restarted with the new firmware.")
        else:
            # Firmware without the USB-start pulse is not seen by the host
            # after the loader starts it.
            logger.info("Disconnect and reconnect USB to start the new firmware.")
        return True

    @staticmethod
    def _hid_isp_loader_ready(touch: bool = False) -> bool:
        """True when hidapi is installed and exactly one PY32 loader is
        attached. With `touch`, True when no loader is attached: the ROM touch
        starts the loader of the identified board, and a loader already on the
        bus is another board.

        Logs the reason and returns False otherwise. Never raises.
        """
        try:
            from firestarter.py32_hid_isp import HidapiMissingError, loader_count

            count = loader_count()
        except HidapiMissingError as e:
            logger.error(str(e))
            return False
        except Exception as e:
            logger.error(f"Could not list USB HID devices: {e}")
            return False
        if touch:
            if count == 0:
                return True
            logger.error(_OTHER_LOADER_ATTACHED)
            return False
        if count == 1:
            return True
        if count == 0:
            logger.error(
                f"The MicroPetal is not in its bootloader. {hid_isp_install_hint()}"
            )
        else:
            logger.error(
                f"{count} PY32 bootloaders are attached. Connect only the board "
                "to install on."
            )
        return False

    @staticmethod
    def _hint_usb_loader_board() -> None:
        """If a PY32 USB-HID loader is on the bus, say so — never raise.

        A MicroPetal Uno in its ROM loader presents no serial port, so the
        generic "cannot determine port" error is misleading if the operator
        forgot `--board micropetal`.
        """
        try:
            from firestarter.py32_hid_isp import loader_present

            if loader_present():
                logger.info("A MicroPetal is in its bootloader. Run: firestarter fw -i")
        except Exception:  # a hint must never break the flow
            pass

    # ------------------------------------------------------------------
    # Target discovery for the CLI (auto_target=True)
    # ------------------------------------------------------------------

    def _choose_target(
        self,
        port_override: str | None,
        board_override: str | None,
        board_explicit: bool,
    ) -> tuple[bool, usb_boards.Target | None]:
        """Find the board to install on. Returns (ok, target).

        A --port typed on this run is obeyed as it is. Otherwise the boards on
        the bus are listed from their USB identity. One board is used, and for
        several the operator is asked. target None with ok True: no board was
        found. ok False: the operator was asked and gave no answer, or there
        is no terminal to ask on (the reason is logged).
        """
        if port_override and self.config_manager.is_transient("port") is True:
            return True, usb_boards.Target(
                port_override, usb_boards.port_kind(port_override), "typed --port"
            )

        hid_board = flash_method(board_override) == FLASH_METHOD_HID_ISP
        include_loader = is_board_available("micropetal") and (
            not board_explicit or hid_board
        )
        targets = usb_boards.list_targets(
            include_ports=True, include_loader=include_loader
        )
        if board_explicit and hid_board:
            # The MicroPetal is either in its loader or runs Firestarter.
            targets = [
                t
                for t in targets
                if t.is_loader or t.kind == usb_boards.KIND_FIRESTARTER
            ]
        elif board_explicit:
            targets = [t for t in targets if not t.is_loader]

        # A port remembered from an earlier run that is still attached but has
        # no known USB identity stays a candidate, as before.
        remembered = port_override if usb_boards.port_present(port_override) else None
        if remembered and all(t.port != remembered for t in targets):
            targets.append(usb_boards.Target(remembered, None, "remembered port"))

        if not targets:
            return True, None
        if len(targets) == 1:
            return True, targets[0]
        chosen = self._ask_target(targets, remembered)
        return chosen is not None, chosen

    def _ask_target(
        self, targets: list[usb_boards.Target], remembered: str | None
    ) -> usb_boards.Target | None:
        """Ask which board to install on. None when there is no terminal."""
        lines = [f"  {i}) {t.describe()}" for i, t in enumerate(targets, 1)]
        listing = "\n".join(lines)
        default = next(
            (i for i, t in enumerate(targets, 1) if t.port == remembered), None
        )
        if self.choose is not None:
            return self.choose(
                "Install the firmware on which board?", list(targets), default
            )
        if not sys.stdin.isatty():
            logger.error(
                "More than one board is attached:\n"
                f"{listing}\n"
                "Name the board to install on with --port <port>, or "
                "disconnect the others."
            )
            return None
        logger.info(f"More than one board is attached:\n{listing}")
        question = "Install the firmware on which board?"
        choices = [str(i) for i in range(1, len(targets) + 1)]
        if default is None:
            choice = IntPrompt.ask(question, choices=choices, show_choices=False)
        else:
            choice = IntPrompt.ask(
                question, choices=choices, default=default, show_choices=False
            )
        return targets[choice - 1]

    @staticmethod
    def _nothing_found_message() -> str:
        """What to do when no board, port or loader was found."""
        message = "No programmer was found. Connect it with USB, or name its port with --port."
        if is_board_available("micropetal"):
            from firestarter.py32_hid_isp import BOOTLOADER_HELP

            message += f" A new MicroPetal: {BOOTLOADER_HELP}"
        return message

    def _ensure_avrdude(self, avrdude_path_override: str | None) -> str | None:
        """The path of an avrdude, found or downloaded. None when there is none
        (the reason is logged). Asks before a download."""
        configured = avrdude_path_override or self.config_manager.get_value(
            "avrdude-path"
        )
        found = avrdude_fetch.find_avrdude(configured)
        if found:
            if avrdude_path_override is None and found != configured:
                self.config_manager.set_value("avrdude-path", found)
            return found

        asset = avrdude_fetch.asset_for_platform()
        if asset is None or not self._can_ask():
            logger.error(
                "avrdude was not found. The firmware of an Arduino board is "
                f"installed with avrdude. {avrdude_fetch.install_hint()}"
            )
            return None
        logger.info(
            "avrdude was not found. The firmware of an Arduino board is "
            "installed with avrdude."
        )
        prompt = (
            f"Download {avrdude_fetch.describe_download(asset)} to "
            f"{avrdude_fetch.tools_dir()}?"
        )
        if not self._ask(prompt):
            logger.error(f"avrdude is needed. {avrdude_fetch.install_hint()}")
            return None
        try:
            path = avrdude_fetch.download_avrdude()
        except avrdude_fetch.AvrdudeDownloadError as e:
            logger.error(f"{e} {avrdude_fetch.install_hint()}")
            return None
        logger.info(f"avrdude is installed at {path}")
        self.config_manager.set_value("avrdude-path", path)
        return path

    def _install_firmware(
        self,
        hex_file_path: str,
        board: str,
        avrdude_path_override: str | None,
        avrdude_config_override: str | None,
        target_port: str | None,
        force: bool = False,
        touch_port: str | None = None,
    ) -> bool:
        """Dispatch to the flasher for this board.

        `touch_port` is a port whose firmware identified itself as this board.
        An HID ISP install sends it the ROM touch when no loader is attached.

        The AVR path is unchanged and still owns its own port/profile handling;
        only the choice of flasher moved out of `manage_firmware_update`.
        """
        if flash_method(board) == FLASH_METHOD_HID_ISP:
            return self._install_with_hid_isp(
                hex_file_path, board, touch_port=touch_port
            )
        return self._install_with_avrdude(
            hex_file_path=hex_file_path,
            board=board,
            avrdude_path_override=avrdude_path_override,
            avrdude_config_override=avrdude_config_override,
            target_port=target_port,
            force=force,
        )

    def manage_firmware_update(self, *args: Any, **kwargs: Any) -> bool:
        """Check the firmware and install a release when asked; see
        `_manage_firmware_update` for the arguments. Returns False on a
        failure. `last_update` says what happened."""
        self.last_update = FirmwareUpdate()
        ok = self._manage_firmware_update(*args, **kwargs)
        if not ok:
            self.last_update.outcome = "failed"
        elif self.last_update.outcome == "failed":
            self.last_update.outcome = "checked"
        return ok

    def _manage_firmware_update(
        self,
        install_flag: bool = False,
        avrdude_path_override: str | None = None,
        avrdude_config_override: str | None = None,
        port_override: str | None = None,
        board_override: str | None = "uno",
        flags: int = 0,
        channel: Literal["stable", "pre", "pinned"] = "stable",
        pinned_version: str | None = None,
        board_explicit: bool = False,
        *,
        app_version: str | None = None,
        auto_target: bool = False,
    ) -> bool:
        """
        Manages the firmware update process: checks version, prompts user, and installs if needed.
        Returns True if an operation (check or install) was successful in some sense, False on major failure.

        channel='stable'  → uses /releases/latest (default, INST-01 non-regression).
        channel='pre'     → selects the highest release, stable or pre-release.
        channel='pinned'  → uses exact tag from pinned_version.

        auto_target=True (the CLI) finds the board from the USB bus, asks
        which one when there are several, finds or offers to download avrdude,
        and offers the install when no firmware answers. Library callers keep
        the explicit behaviour of the arguments.
        """
        restrict_to_port: bool | None = None
        loader_target = False
        target_kind: str | None = None
        if auto_target:
            ok, target = self._choose_target(
                port_override, board_override, board_explicit
            )
            if not ok:
                return self._fail("No board was chosen to install on.")
            if target is None:
                return self._fail(self._nothing_found_message())
            target_kind = target.kind
            if target.is_loader:
                loader_target = True
                port_override = None
            else:
                port_override = target.port
                restrict_to_port = True

        if loader_target:
            # A PY32 ROM loader has no serial port and runs no firmware.
            connected_port, current_version, current_board = None, None, None
        else:
            extra = {} if restrict_to_port is None else {"restrict_to_port": True}
            connected_port, current_version, current_board = (
                self.check_current_firmware(
                    preferred_port=port_override, flags=flags, **extra
                )
            )
        if current_board and current_board.lower() == _LEGACY_MICROPETAL_BOARD:
            # Older MicroPetal images report the former board name.
            current_board = "micropetal"
        self.last_update.current_version = current_version
        self.last_update.port = connected_port or port_override

        # Use board detected from firmware if available, else use CLI override or default
        # Resolved BEFORE the port check: a USB-HID board sitting in its loader
        # answers no identity query and exposes no serial port, so the board is
        # what decides whether a port is required at all.
        board_to_use = current_board or board_override
        if loader_target and not board_explicit:
            # The MicroPetal Uno is the only board with a PY32 ROM loader.
            board_to_use = "micropetal"
        elif (
            target_kind == usb_boards.KIND_FIRESTARTER
            and not current_board
            and not board_explicit
            and is_board_available("micropetal")
        ):
            # Only the MicroPetal Uno has the Firestarter USB identity. Its
            # firmware did not answer, so the BOOT jumper is the way in.
            board_to_use = "micropetal"

        # A detected board silently wins over --board. That is right when --board
        # was left at its default, and dangerous when it was not: asking for
        # --board micropetal while an AVR programmer happens to be attached would
        # retarget the install at the AVR board and flash it. Refuse the conflict
        # instead of picking a side.
        if (
            board_explicit
            and current_board
            and board_override
            and current_board.lower() != board_override.lower()
        ):
            return self._fail(
                f"--board {board_override} was requested but the programmer on "
                f"{connected_port} identifies as {current_board}. Refusing to "
                f"install: unplug the {current_board} board, or drop --board to "
                f"target it."
            )

        self.last_update.board = board_to_use
        method = flash_method(board_to_use)
        force_install = flags & FLAG_FORCE

        # No firmware answered, but the board is known: offer the install
        # instead of telling the operator to run the command again with -i.
        if (
            auto_target
            and not current_version
            and not install_flag
            and not force_install
            and (loader_target or port_override)
            and self._can_ask()
        ):
            question = (
                "The MicroPetal is in its bootloader. Install the firmware now?"
                if loader_target
                else f"No Firestarter firmware answered on {port_override}. "
                "Install the firmware now?"
            )
            if not self._ask(question):
                logger.info("Firmware installation cancelled by user.")
                return self._done("declined")
            install_flag = True

        # The ROM touch (a 1200-baud DTR close) restarts a running MicroPetal
        # in its ROM loader. Send it only to the port whose firmware identified
        # itself as this board: the same touch starts a Leonardo's bootloader.
        # board_to_use is current_board whenever the firmware identified itself.
        touch_port = (
            connected_port
            if method == FLASH_METHOD_HID_ISP
            and current_board
            and has_rom_touch(current_version)
            else None
        )

        # An HID ISP board can only be flashed from its ROM loader. Check for
        # the loader, or a running board that can be touched into it, before
        # the release lookup and the download, so a board that cannot get
        # there gets the jumper instructions instead of a download followed by
        # a failure.
        if (
            method == FLASH_METHOD_HID_ISP
            and (install_flag or force_install)
            and not self._hid_isp_loader_ready(touch=bool(touch_port))
        ):
            return self._fail(
                f"The {board_to_use} is not in its loader. {hid_isp_install_hint()}"
            )

        # Flash the port the identity CAME FROM; fall back to the override only
        # when nothing was identified (the blind-install path below).
        #
        # The order matters and used to be reversed (`port_override or
        # connected_port`), which let the board and the target come from
        # DIFFERENT ports: a port named on this invocation now restricts the
        # probe, but a port merely REMEMBERED in config does not, so the probe
        # could answer from port Y while the override still pointed the flash at
        # port X — board Y's release asset written to board X. avrdude's
        # part-signature check was the only thing standing in the way, and it
        # only helps while the two boards have different MCUs; two Unos would
        # both be `atmega328p -c arduino` and the wrong image would land silently.
        #
        # `connected_port` first makes that composition unrepresentable rather
        # than merely unlikely: whenever there is an identity, it and the target
        # are the same port by construction. When there is no identity there is
        # nothing to mismatch, and the operator's named port is used.
        port_to_use = connected_port or port_override
        if not port_to_use and method not in _PORTLESS_FLASH_METHODS:
            self._hint_usb_loader_board()
            return self._fail(
                "Cannot determine port for programmer. Please specify with --port."
            )

        # MCU detection. Only when no firmware identified itself, an install was
        # asked for, and the board is flashed by avrdude. The signature picks
        # the board when --board was not given, and guards it when it was.
        avrdude_ready = False
        signature_checked = False
        if (
            not current_board
            and (install_flag or force_install)
            and port_to_use
            and method == FLASH_METHOD_AVRDUDE
        ):
            if auto_target:
                avrdude_path_override = self._ensure_avrdude(avrdude_path_override)
                if not avrdude_path_override:
                    return self._fail(
                        f"avrdude is needed. {avrdude_fetch.install_hint()}"
                    )
                avrdude_ready = True
            detected = detect_avr_board(
                port_to_use,
                avrdude_path_override or self.config_manager.get_value("avrdude-path"),
                avrdude_config_override
                or self.config_manager.get_value("avrdude-config-path"),
                kind=usb_boards.port_kind(port_to_use),
            )
            if detected:
                detected_board, signature, detected_port = detected
                signature_checked = (
                    not board_explicit
                    or (board_override or "").lower() == detected_board
                )
                if detected_port != port_to_use:
                    logger.debug(f"The board is now on {detected_port}.")
                    port_to_use = detected_port
                if not board_explicit:
                    logger.info(
                        f"Detected {detected_board} (MCU signature 0x{signature})."
                    )
                    board_to_use = detected_board
                    board_explicit = True
                elif (board_override or "").lower() != detected_board:
                    message = (
                        f"--board {board_override} was requested but the MCU "
                        f"signature 0x{signature} on {port_to_use} is a "
                        f"{detected_board}. Installing the wrong image can "
                        "damage the firmware."
                    )
                    if not force_install:
                        return self._fail(message + " Use --force to install anyway.")
                    logger.warning(message + " Continuing because of --force.")

        if app_version is None:
            # Dereferenced at call time, not bound at import, so a test can
            # monkeypatch firestarter.__version__ without reloading this module.
            import firestarter as _pkg

            app_version = _pkg.__version__
        latest_version, download_url = self.fetch_release_info(
            channel=channel,
            version=pinned_version,
            board=board_to_use,
            app_version=app_version,
        )
        self.last_update.latest_version = latest_version
        self.last_update.board = board_to_use
        self.last_update.port = port_to_use

        # Guard the release tag where it is BORN, not on each branch that
        # flashes it. --force, --install, the interactive Confirm.ask and the
        # blind-install branch are four routes to this one value, so a check
        # here makes "a refused release reaches the flasher" unrepresentable
        # rather than merely covered. It also runs before Confirm.ask, so the
        # operator is never asked "Update now?" and then refused the yes.
        #
        # Deliberately ABOVE the is_up_to_date short-circuit: a board already
        # running a feature version this host cannot drive must refuse, not
        # report "already up to date".
        #
        # `_resolve_fw_channel` in cli_handlers.py puts a pre-release CLI on the
        # pre channel, which is the channel most likely to be ahead of
        # it. That raises how often this refusal fires. Do not "fix" the channel
        # choice to avoid the refusal -- the refusal is the point.
        #
        # The same call refuses a pre-release on a stable CLI. That covers a
        # library caller that asks a stable CLI for channel="pre".
        require_installable_release(app_version, latest_version)

        if not current_version and not install_flag and not force_install:
            # Failed to get current version and no intent to install.
            return self._fail(
                "Could not determine current firmware version. Use --install or --force to proceed with installation."
            )

        # Blind install. When the running firmware could not be identified, an
        # install is still possible and is in fact the ONLY way off firmware too
        # old to speak the current protocol: avrdude drives the BOOTLOADER, not
        # the firmware, so the running image never has to be readable. What is
        # NOT safe is guessing WHICH image to write — with no identity to go on,
        # `board_to_use` collapses to the `--board` default, so an unspecified
        # board would silently resolve the `uno` asset for whatever is attached.
        # Require the operator to name the board instead of defaulting.
        # A portless (USB-HID) board is exempt: it exposes no serial port at all, so
        # having no identified firmware is its NORMAL state rather than an
        # ambiguity, and the only way `board_to_use` can name such a board is
        # for the caller to have named it. There is nothing to confuse it with.
        identity_optional = method in _PORTLESS_FLASH_METHODS
        if not current_version and (install_flag or force_install):
            if not board_explicit and not identity_optional:
                return self._fail(
                    "Could not identify the programmer, so the firmware image "
                    "cannot be chosen automatically. Re-run naming the board "
                    "explicitly to install without identification, e.g. "
                    "'fw --board uno --install' (see 'fw --help' for the boards "
                    f"this build supports). Guessing '{board_to_use}' could "
                    "write the wrong image to the attached board."
                )
            if not identity_optional and not signature_checked:
                logger.warning(
                    f"Programmer not identified; installing the {board_to_use} "
                    "image as explicitly requested. The board is not verified "
                    "before flashing — avrdude's part-signature check is the "
                    "only guard."
                )

        # A stable CLI runs a stable release on its own feature version only. A
        # board on anything else is never up to date, even when its version is
        # higher: a stable 3.2.6 CLI moves a 3.2.3b1 board to 3.2.2.
        mismatched = bool(
            current_version
            and is_prerelease_version(app_version) is False
            and not matches_stable_cli(app_version, current_version)
        )
        is_up_to_date = False
        if mismatched:
            logger.warning(
                f"Firmware {current_version} does not match CLI {app_version}. "
                "A stable CLI uses a stable firmware release with the same "
                "major.minor version."
            )
        elif current_version and latest_version:
            is_up_to_date = self._compare_versions(current_version, latest_version)

        if is_up_to_date and not force_install:
            logger.info(
                f"Firmware is already up to date (version {current_version} for {board_to_use}). Use --force to reinstall."
            )
            return self._done("up-to-date")  # Successfully checked, no update needed

        # Determine if installation should proceed
        should_install_now = False
        if force_install:
            logger.info(f"Forcing firmware installation for {board_to_use}.")
            should_install_now = True
        elif install_flag:
            if not is_up_to_date:
                logger.info(
                    f"Proceeding with firmware update for {board_to_use} (current: {current_version or 'none'}, latest: {latest_version})."
                )
                should_install_now = True
            else:  # install_flag is true, but already up-to-date
                logger.info(
                    f"Firmware for {board_to_use} is already version {latest_version}. Use --force to reinstall."
                )
                self._done("up-to-date")
                # No installation needed unless forced
        elif (
            not is_up_to_date and current_version and latest_version
        ):  # No flags, but update available
            if method == FLASH_METHOD_HID_ISP and not touch_port:
                # Firmware without the ROM touch cannot be put in its loader
                # from here. Say how to install instead of prompting.
                logger.info(
                    f"New firmware {latest_version} available for {board_to_use} "
                    f"(current: {current_version}). {hid_isp_install_hint()}"
                )
                return self._done("available", hid_isp_install_hint())
            prompt = (
                f"Install firmware {latest_version} for {board_to_use} (current: {current_version})?"
                if mismatched
                else f"New firmware {latest_version} available for {board_to_use} (current: {current_version}). Update now?"
            )
            if self._ask(prompt):
                should_install_now = True
            else:
                logger.info("Firmware update cancelled by user.")
                self._done("declined")
        elif not current_version and (
            install_flag or force_install
        ):  # No current version, but user wants to install
            logger.info(
                f"No current firmware version detected. Proceeding with installation of latest version for {board_to_use}."
            )
            should_install_now = True

        if should_install_now:
            if not download_url or not latest_version:
                return self._fail(
                    f"Cannot install: latest firmware URL or version for {board_to_use} is not available."
                )

            # The prompt path reaches here without the check above.
            if method == FLASH_METHOD_HID_ISP and not self._hid_isp_loader_ready(
                touch=bool(touch_port)
            ):
                return self._fail(
                    f"The {board_to_use} is not in its loader. {hid_isp_install_hint()}"
                )
            if auto_target and method == FLASH_METHOD_AVRDUDE and not avrdude_ready:
                avrdude_path_override = self._ensure_avrdude(avrdude_path_override)
                if not avrdude_path_override:
                    return self._fail(
                        f"avrdude is needed. {avrdude_fetch.install_hint()}"
                    )

            hex_file = self._download_firmware_file(download_url)
            if not hex_file:
                return self._fail("Firmware download failed. Installation aborted.")

            try:
                installed = self._install_firmware(
                    hex_file_path=hex_file,
                    board=board_to_use,
                    avrdude_path_override=avrdude_path_override,
                    avrdude_config_override=avrdude_config_override,
                    target_port=port_to_use,
                    force=bool(force_install),
                    touch_port=touch_port,
                )
                if not installed:
                    return self._fail(
                        f"The firmware install on the {board_to_use} failed. "
                        "The log has the detail."
                    )
                return self._done("installed")
            finally:
                if os.path.exists(hex_file):
                    try:
                        os.remove(hex_file)
                        logger.debug(f"Cleaned up downloaded firmware: {hex_file}")
                    except OSError as e:
                        logger.warning(
                            f"Could not remove temporary firmware file {hex_file}: {e}"
                        )

        if not latest_version or not download_url:
            endpoint = _endpoint_for_channel(channel, pinned_version)
            return self._fail(
                f"Could not resolve a firmware release for {board_to_use} from "
                f"{endpoint}. The installed firmware version was not compared "
                "against any release."
            )

        return True  # No installation performed, but process completed as expected
