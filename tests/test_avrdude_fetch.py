"""Find avrdude, or download the pinned avrdude release (avrdude_fetch)."""

import hashlib
import io
import stat
import tarfile
import zipfile
from pathlib import Path

import pytest

from firestarter import avrdude_fetch
from firestarter.avrdude_fetch import AvrdudeDownloadError


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An empty home folder, an empty PATH and a Linux x86-64 computer."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    monkeypatch.setattr(avrdude_fetch, "_TOOLS_DIR", tmp_path / "tools" / "avrdude")
    monkeypatch.setattr(avrdude_fetch.sys, "platform", "linux")
    monkeypatch.setattr(avrdude_fetch.platform, "system", lambda: "Linux")
    monkeypatch.setattr(avrdude_fetch.platform, "machine", lambda: "x86_64")
    return tmp_path


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755)
    return path


def _tar(entries: dict[str, bytes], top="avrdude_Linux_64bit") -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tf:
        for name, data in entries.items():
            info = tarfile.TarInfo(f"{top}/{name}" if top else name)
            info.size = len(data)
            info.mode = 0o755 if name.endswith("avrdude") else 0o644
            tf.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _pin(monkeypatch, asset: str, archive: bytes) -> None:
    digest = hashlib.sha256(archive).hexdigest()
    monkeypatch.setattr(avrdude_fetch, "asset_for_platform", lambda: (asset, digest))


class TestFind:
    def test_none_when_nothing_is_installed(self, home):
        assert avrdude_fetch.find_avrdude() is None

    def test_preferred_file_and_folder(self, home):
        exe = _executable(home / "custom" / "avrdude")
        assert avrdude_fetch.find_avrdude(str(exe)) == str(exe)
        assert avrdude_fetch.find_avrdude(str(exe.parent)) == str(exe)

    def test_gone_preferred_path_does_not_stop_the_search(self, home):
        exe = _executable(home / ".platformio/packages/tool-avrdude/avrdude")
        assert avrdude_fetch.find_avrdude(str(home / "gone")) == str(exe)

    def test_path_comes_before_the_tool_folders(self, home, monkeypatch):
        _executable(home / ".platformio/packages/tool-avrdude/avrdude")
        on_path = _executable(home / "bin" / "avrdude")
        monkeypatch.setenv("PATH", str(on_path.parent))
        assert avrdude_fetch.find_avrdude() == str(on_path)

    def test_arduino_ide_newest_version_first(self, home):
        tools = home / ".arduino15/packages/arduino/tools/avrdude"
        _executable(tools / "6.3.0-arduino17/bin/avrdude")
        newest = _executable(tools / "7.1.0-arduino3/bin/avrdude")
        assert avrdude_fetch.find_avrdude() == str(newest)

    def test_downloaded_copy_is_found_last(self, home):
        exe = _executable(avrdude_fetch.tools_dir() / "avrdude_Linux_64bit/bin/avrdude")
        assert avrdude_fetch.find_avrdude() == str(exe)


class TestDownload:
    def test_tar_is_checked_unpacked_and_executable(self, home, monkeypatch):
        archive = _tar({"bin/avrdude": b"ELF", "etc/avrdude.conf": b"# conf"})
        _pin(monkeypatch, "avrdude_v8.3_Linux_64bit.tar.gz", archive)
        urls = []
        path = avrdude_fetch.download_avrdude(lambda url: urls.append(url) or archive)
        assert urls == [
            "https://github.com/avrdudes/avrdude/releases/download/v8.3/"
            "avrdude_v8.3_Linux_64bit.tar.gz"
        ]
        exe = Path(path)
        assert exe.read_bytes() == b"ELF"
        assert exe.stat().st_mode & stat.S_IXUSR
        assert (exe.parent.parent / "etc/avrdude.conf").read_bytes() == b"# conf"
        assert avrdude_fetch.find_avrdude() == path

    def test_windows_zip(self, home, monkeypatch):
        monkeypatch.setattr(avrdude_fetch.sys, "platform", "win32")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr("avrdude.exe", b"MZ")
            zf.writestr("avrdude.conf", b"# conf")
        archive = buffer.getvalue()
        _pin(monkeypatch, "avrdude-v8.3-windows-x64.zip", archive)
        path = avrdude_fetch.download_avrdude(lambda url: archive)
        assert Path(path) == avrdude_fetch.tools_dir() / "avrdude.exe"

    def test_checksum_mismatch_installs_nothing(self, home, monkeypatch):
        archive = _tar({"bin/avrdude": b"ELF"})
        monkeypatch.setattr(
            avrdude_fetch, "asset_for_platform", lambda: ("a.tar.gz", "0" * 64)
        )
        with pytest.raises(AvrdudeDownloadError, match="SHA-256"):
            avrdude_fetch.download_avrdude(lambda url: archive)
        assert not avrdude_fetch.tools_dir().exists()

    @pytest.mark.parametrize("name", ["../evil", "/etc/evil", "a/../../evil"])
    def test_unsafe_archive_path_is_refused(self, home, monkeypatch, name):
        archive = _tar({name: b"x"}, top="")
        _pin(monkeypatch, "a.tar.gz", archive)
        with pytest.raises(AvrdudeDownloadError, match="unsafe path"):
            avrdude_fetch.download_avrdude(lambda url: archive)
        assert not (home / "evil").exists()
        assert not avrdude_fetch.tools_dir().exists()

    def test_network_failure_is_a_download_error(self, home, monkeypatch):
        _pin(monkeypatch, "a.tar.gz", b"")

        def fail(url):
            raise OSError("offline")

        with pytest.raises(AvrdudeDownloadError, match="offline"):
            avrdude_fetch.download_avrdude(fail)

    def test_unknown_platform(self, home, monkeypatch):
        monkeypatch.setattr(avrdude_fetch.platform, "machine", lambda: "riscv64")
        assert avrdude_fetch.asset_for_platform() is None
        with pytest.raises(AvrdudeDownloadError, match="no avrdude"):
            avrdude_fetch.download_avrdude(lambda url: b"")

    @pytest.mark.parametrize(
        ("system", "machine", "asset"),
        [
            ("Linux", "x86_64", "avrdude_v8.3_Linux_64bit.tar.gz"),
            ("Linux", "aarch64", "avrdude_v8.3_Linux_ARM64.tar.gz"),
            ("Darwin", "arm64", "avrdude_v8.3_macOS_64bit.tar.gz"),
            ("Windows", "AMD64", "avrdude-v8.3-windows-x64.zip"),
            ("Windows", "ARM64", "avrdude-v8.3-windows-arm64.zip"),
            ("Windows", "x86", "avrdude-v8.3-windows-x86.zip"),
        ],
    )
    def test_asset_per_platform(self, monkeypatch, system, machine, asset):
        monkeypatch.setattr(avrdude_fetch.platform, "system", lambda: system)
        monkeypatch.setattr(avrdude_fetch.platform, "machine", lambda: machine)
        name, digest = avrdude_fetch.asset_for_platform()
        assert name == asset
        assert len(digest) == 64


def test_install_hint_names_the_package_manager(home):
    assert "apt install avrdude" in avrdude_fetch.install_hint()
