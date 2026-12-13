"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Find avrdude, or download a pinned avrdude release.

`fw` installs firmware on the AVR boards with avrdude. A user who has the
Arduino IDE or PlatformIO already has an avrdude: `find_avrdude` looks in their
folders as well as on PATH. When there is none, `download_avrdude` gets the
avrdude 8.3 release build for this platform from the avrdude project on
GitHub, checks its SHA-256 against the value pinned here, and unpacks it in
~/.firestarter/tools. The CLI asks the user before it downloads.
"""

from __future__ import annotations

import hashlib
import io
import os
import platform
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

AVRDUDE_VERSION = "8.3"
_RELEASE_URL = (
    f"https://github.com/avrdudes/avrdude/releases/download/v{AVRDUDE_VERSION}/"
)
_TOOLS_DIR = Path.home() / ".firestarter" / "tools" / f"avrdude-{AVRDUDE_VERSION}"
_DOWNLOAD_TIMEOUT_S = 60

# (platform.system().lower(), platform.machine().lower()) -> (asset, sha256).
# The SHA-256 values are of the v8.3 release assets, recorded 2026-12-13. Each
# build links only the system libraries (glibc on Linux, the system frameworks
# on macOS). The macOS build is x86-64; an Apple-silicon Mac runs it in Rosetta.
_LINUX_X64 = (
    "avrdude_v8.3_Linux_64bit.tar.gz",
    "ef7461a5e09d666dcbeedb9bcb451cb21d0f1ce1c885a6700462bb6c9518fb46",
)
_LINUX_ARM64 = (
    "avrdude_v8.3_Linux_ARM64.tar.gz",
    "3644f7e43b0e65697ae02ed118e0691bee10439993b6026c9e0072dd44fe2983",
)
_MACOS = (
    "avrdude_v8.3_macOS_64bit.tar.gz",
    "ad0268e2d24dd4ade1366c783a5c1f25386d0a737b4b07494246a1eedbdfc9eb",
)
_WINDOWS_X64 = (
    "avrdude-v8.3-windows-x64.zip",
    "8630c7d8bb9682a1685aaa9ad42550ae1131c9d13528f0d20975368ba615e9b0",
)
_WINDOWS_X86 = (
    "avrdude-v8.3-windows-x86.zip",
    "4d0dd70f56f8373bb728093de16e7e5f1b3e0d26ac0e40d57f02df0ad2e4e776",
)
_WINDOWS_ARM64 = (
    "avrdude-v8.3-windows-arm64.zip",
    "6fffcecd9b87d2d14c6b9983c4cd41ac3963896c58efd18d630c307c9520620e",
)
_ASSETS: dict[tuple[str, str], tuple[str, str]] = {
    ("linux", "x86_64"): _LINUX_X64,
    ("linux", "amd64"): _LINUX_X64,
    ("linux", "aarch64"): _LINUX_ARM64,
    ("linux", "arm64"): _LINUX_ARM64,
    ("darwin", "x86_64"): _MACOS,
    ("darwin", "arm64"): _MACOS,
    ("windows", "amd64"): _WINDOWS_X64,
    ("windows", "x86_64"): _WINDOWS_X64,
    ("windows", "x86"): _WINDOWS_X86,
    ("windows", "i686"): _WINDOWS_X86,
    ("windows", "arm64"): _WINDOWS_ARM64,
}


class AvrdudeDownloadError(Exception):
    """The avrdude download, its check or its unpacking failed."""


def _is_windows() -> bool:
    return sys.platform.startswith("win")


def _executable_name() -> str:
    return "avrdude.exe" if _is_windows() else "avrdude"


def tools_dir() -> Path:
    """Where `download_avrdude` unpacks avrdude."""
    return _TOOLS_DIR


def asset_for_platform() -> tuple[str, str] | None:
    """(asset name, sha256) of the avrdude build for this computer, or None."""
    key = (platform.system().lower(), platform.machine().lower())
    return _ASSETS.get(key)


def _is_executable(path: Path) -> bool:
    return path.is_file() and (_is_windows() or os.access(path, os.X_OK))


def _search_dirs() -> list[Path]:
    """Folders that hold an avrdude of the Arduino IDE, PlatformIO or an
    earlier download. Newest version first within each tool."""
    home = Path.home()
    roots = [home / ".arduino15", home / "Library" / "Arduino15"]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        roots.append(Path(local_app_data) / "Arduino15")
    dirs: list[Path] = []
    for root in roots:
        tools = root / "packages" / "arduino" / "tools" / "avrdude"
        dirs += sorted(tools.glob("*/bin"), reverse=True)
    platformio = home / ".platformio" / "packages"
    dirs += sorted(platformio.glob("tool-avrdude*"), reverse=True)
    return dirs


def find_avrdude(preferred: str | None = None) -> str | None:
    """The path of an avrdude, or None.

    Order: `preferred` (a file or the folder that holds it), PATH, the Arduino
    IDE, PlatformIO, then a downloaded copy. A `preferred` that is gone does
    not stop the search.
    """
    executable = _executable_name()
    if preferred:
        for option in (preferred, str(Path(preferred) / executable)):
            found = shutil.which(option)
            if found:
                return found
    found = shutil.which("avrdude")
    if found:
        return found
    for folder in _search_dirs():
        candidate = folder / executable
        if _is_executable(candidate):
            return str(candidate)
    return _find_in_tools()


def install_hint() -> str:
    """How to install avrdude on this operating system."""
    if _is_windows():
        how = "install the Arduino IDE, or download avrdude from"
        return f"To get avrdude, {how} https://github.com/avrdudes/avrdude/releases"
    if sys.platform == "darwin":
        return "To get avrdude, run: brew install avrdude (or install the Arduino IDE)"
    return (
        "To get avrdude, install it with the package manager, for example: "
        "sudo apt install avrdude, sudo dnf install avrdude or "
        "sudo pacman -S avrdude"
    )


def _safe_member_path(dest: Path, name: str) -> Path:
    """The path where archive member `name` goes. Refuses a path outside dest."""
    parts = PurePosixPath(name.replace("\\", "/")).parts
    if not parts or parts[0] in ("/", "") or ".." in parts or ":" in parts[0]:
        raise AvrdudeDownloadError(f"The archive has an unsafe path: {name!r}")
    return dest.joinpath(*parts)


def _unpack(archive: bytes, asset: str, dest: Path) -> None:
    """Unpack the regular files and folders of the archive into dest."""
    if asset.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(archive)) as zf:
            for info in zf.infolist():
                target = _safe_member_path(dest, info.filename)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(info))
        return
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tf:
        for member in tf.getmembers():
            target = _safe_member_path(dest, member.name)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                source = tf.extractfile(member)
                if source is None:
                    raise AvrdudeDownloadError(f"Cannot read {member.name!r}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(source.read())
                if member.mode & stat.S_IXUSR:
                    target.chmod(0o755)
            else:
                raise AvrdudeDownloadError(
                    f"The archive has an unexpected entry: {member.name!r}"
                )


def _get(url: str) -> bytes:
    import requests

    response = requests.get(url, timeout=_DOWNLOAD_TIMEOUT_S)
    response.raise_for_status()
    return response.content


def download_avrdude(fetch: Callable[[str], bytes] | None = None) -> str:
    """Download, check and unpack avrdude. Returns the path of the executable.

    Raises AvrdudeDownloadError. Nothing is written to the tools folder unless
    the SHA-256 matches.
    """
    asset_info = asset_for_platform()
    if asset_info is None:
        raise AvrdudeDownloadError(
            f"There is no avrdude {AVRDUDE_VERSION} build for "
            f"{platform.system()} {platform.machine()}. {install_hint()}"
        )
    asset, expected = asset_info
    url = _RELEASE_URL + asset
    try:
        archive = (fetch or _get)(url)
    except Exception as e:
        raise AvrdudeDownloadError(f"Could not download {url}: {e}") from e
    actual = hashlib.sha256(archive).hexdigest()
    if actual != expected:
        raise AvrdudeDownloadError(
            f"The download of {asset} has SHA-256 {actual}, not the expected "
            f"{expected}. It was not installed."
        )

    dest = tools_dir()
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="avrdude-", dir=dest.parent))
    try:
        _unpack(archive, asset, staging)
        if dest.exists():
            shutil.rmtree(dest)
        staging.rename(dest)
    except AvrdudeDownloadError:
        raise
    except OSError as e:
        raise AvrdudeDownloadError(f"Could not unpack avrdude in {dest}: {e}") from e
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

    found = _find_in_tools()
    if found is None:
        raise AvrdudeDownloadError(
            f"The avrdude archive {asset} has no {_executable_name()}."
        )
    return found


def _find_in_tools() -> str | None:
    executable = _executable_name()
    for folder in [*sorted(tools_dir().glob("*/bin")), tools_dir()]:
        candidate = folder / executable
        if _is_executable(candidate):
            return str(candidate)
    return None


def describe_download(asset_info: tuple[str, str]) -> str:
    """A one-line description of what `download_avrdude` gets, for a prompt."""
    asset = asset_info[0]
    return f"avrdude {AVRDUDE_VERSION} ({asset}) from github.com/avrdudes/avrdude"
