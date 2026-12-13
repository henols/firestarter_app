"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

USB-HID ISP install for the MicroPetal Uno, against a simulated PY32F07x ROM
loader. The simulation follows the report framing of the real loader as used by
puyaisp: every reply byte arrives in its own input report, and GET-style
replies send the ACK and the data in two reports.
"""

from __future__ import annotations

import os
import sys
import types

import pytest

from firestarter import firmware, py32_hid_isp
from firestarter.exceptions import FirmwareOperationError
from firestarter.py32_hid_isp import (
    APP_REGION_END,
    CONFIG_REGION_START,
    FLASH_BASE,
    FLASH_SIZE,
    OPTION_ADDR,
    OPTION_SIZE,
    REPORT_SIZE,
    HidIspAccessError,
    HidIspDeviceNotFoundError,
    HidIspProtocolError,
    HidIspVerifyError,
    Py32HidIspFlasher,
)
from firestarter.py32_image import ImageError

ACK, NACK = 0x79, 0x1F


class FakeLoader:
    """In-memory PY32F07x ROM loader behind the hidapi device API."""

    def __init__(self, flash: bytes | None = None, chip_id: int = 0x0448) -> None:
        self.flash = bytearray(flash if flash is not None else b"\xff" * FLASH_SIZE)
        self.options = bytearray(range(OPTION_SIZE))
        self.chip_id = chip_id
        self.locked = False
        self.corrupt_write = False
        self.change_options_on_erase = False
        self.out: list[bytes] = []
        self.inbox: list[bytes] = []
        self.state: tuple = ("idle",)
        self.erases = 0
        self.go_address: int | None = None
        self.closed = False

    # hidapi surface ------------------------------------------------------
    def write(self, data: bytes) -> int:
        assert data[0] == 0 and len(data) == REPORT_SIZE + 1
        self._handle(bytes(data[1:]))
        return len(data)

    def read(self, size: int, timeout_ms: int = 0) -> list[int]:
        return list(self.inbox.pop(0)) if self.inbox else []

    def close(self) -> None:
        self.closed = True

    # loader --------------------------------------------------------------
    def _reply(self, *values: int) -> None:
        for v in values:
            self.inbox.append(bytes([v]) + bytes(REPORT_SIZE - 1))

    def _report(self, data: bytes) -> None:
        self.inbox.append(data + bytes(REPORT_SIZE - len(data)))

    def _handle(self, report: bytes) -> None:
        state = self.state
        kind = state[0]
        if kind == "idle":
            if report == bytes([0x7F]) * REPORT_SIZE:
                self._reply(ACK)
                return
            cmd, check = report[0], report[1]
            assert cmd ^ check == 0xFF
            if cmd == 0x00:
                self._reply(ACK)
                self._report(bytes([1, 0x10, 0x00, ACK]))
            elif cmd == 0x02:
                self._reply(ACK)
                self._report(
                    bytes([1]) + self.chip_id.to_bytes(2, "big") + bytes([ACK])
                )
            elif cmd == 0x11:
                if self.locked:
                    self._reply(NACK)
                    return
                self._reply(ACK)
                self.state = ("read_addr",)
            elif cmd == 0x31:
                self._reply(ACK)
                self.state = ("write_addr",)
            elif cmd == 0x44:
                self._reply(ACK)
                self.state = ("erase_code",)
            elif cmd == 0x21:
                self._reply(ACK)
                self.state = ("go_addr",)
            else:
                self._reply(NACK)
        elif kind in ("read_addr", "write_addr", "go_addr"):
            addr = int.from_bytes(report[:4], "big")
            parity = report[0] ^ report[1] ^ report[2] ^ report[3]
            assert parity == report[4]
            self._reply(ACK)
            if kind == "read_addr":
                self.state = ("read_len", addr)
            elif kind == "write_addr":
                self.state = ("write_len", addr)
            else:
                self.go_address = addr
                self.state = ("idle",)
        elif kind == "read_len":
            n = report[0] + 1
            assert report[0] ^ report[1] == 0xFF
            self._reply(ACK)
            data = self._mem(state[1], n)
            for i in range(0, n, REPORT_SIZE):
                self._report(data[i : i + REPORT_SIZE])
            self.state = ("idle",)
        elif kind == "write_len":
            self.state = ("write_data", state[1], report[0] + 1, b"")
        elif kind == "write_data":
            _, addr, n, got = state
            got += report
            if len(got) < n + 1:
                self.state = ("write_data", addr, n, got)
                return
            block, parity = got[:n], got[n]
            calc = n - 1
            for b in block:
                calc ^= b
            assert calc == parity
            off = addr - FLASH_BASE
            assert 0 <= off and off + n <= FLASH_SIZE
            for i, b in enumerate(block):
                self.flash[off + i] &= b  # flash can only clear bits
            if self.corrupt_write and addr == FLASH_BASE:
                self.flash[off] ^= 0x01
            self._reply(ACK)
            self.state = ("idle",)
        elif kind == "erase_code":
            assert report[:2] == b"\xff\xff"
            self.state = ("erase_check",)
        elif kind == "erase_check":
            self.flash[:] = b"\xff" * FLASH_SIZE
            self.erases += 1
            if self.change_options_on_erase:
                self.options[0] ^= 0xFF
            self._reply(0xAA, ACK)
            self.state = ("idle",)

    def _mem(self, addr: int, n: int) -> bytes:
        if addr == OPTION_ADDR:
            return bytes(self.options[:n])
        off = addr - FLASH_BASE
        return bytes(self.flash[off : off + n])


def _sketch_flash() -> bytes:
    flash = bytearray(b"\xff" * FLASH_SIZE)
    flash[:300] = bytes((i * 7) & 0xFF for i in range(300))  # an old sketch
    cfg = CONFIG_REGION_START - FLASH_BASE
    flash[cfg : cfg + 32] = b"PRUR" + bytes(range(28))  # saved configuration
    return bytes(flash)


def _flasher(loader: FakeLoader) -> Py32HidIspFlasher:
    return Py32HidIspFlasher(opener=lambda: (loader, "2023032310"))


@pytest.fixture
def image(tmp_path) -> tuple[str, bytes]:
    payload = bytes((i * 13 + 5) & 0xFF for i in range(1001))  # not a multiple of 4
    path = tmp_path / "firestarter_micropetal.bin"
    path.write_bytes(payload)
    return str(path), payload


class TestFlash:
    def test_writes_image_keeps_config_and_options_and_starts_it(self, image):
        path, payload = image
        before = _sketch_flash()
        loader = FakeLoader(before)
        options = bytes(loader.options)
        backups: list[bytes] = []

        result = _flasher(loader).flash(path, backup=backups.append)

        assert loader.flash[: len(payload)] == payload
        assert loader.flash[len(payload) : 1004] == b"\xff" * 3  # padded to 4
        assert loader.flash[1004 : CONFIG_REGION_START - FLASH_BASE] == b"\xff" * (
            CONFIG_REGION_START - FLASH_BASE - 1004
        )
        cfg = CONFIG_REGION_START - FLASH_BASE
        assert bytes(loader.flash[cfg:]) == before[cfg:]
        assert bytes(loader.options) == options
        assert backups == [before]
        assert result.previous_flash == before
        assert result.config_restored is True
        assert loader.erases == 1
        assert loader.go_address == FLASH_BASE
        assert loader.closed

    def test_blank_config_is_not_rewritten(self, image):
        path, _ = image
        loader = FakeLoader()
        result = _flasher(loader).flash(path)
        assert result.config_restored is False
        cfg = CONFIG_REGION_START - FLASH_BASE
        assert bytes(loader.flash[cfg:]) == b"\xff" * (FLASH_SIZE - cfg)

    def test_intel_hex_at_flash_base_is_accepted(self, tmp_path):
        loader = FakeLoader()
        hex_path = tmp_path / "fw.hex"
        hex_path.write_text(
            ":020000040800F2\n:0400000001020304F2\n:00000001FF\n", encoding="ascii"
        )
        _flasher(loader).flash(str(hex_path))
        assert loader.flash[:4] == b"\x01\x02\x03\x04"

    def test_backup_failure_aborts_before_the_erase(self, image):
        path, _ = image
        loader = FakeLoader(_sketch_flash())

        def broken(_flash: bytes) -> None:
            raise OSError("disk full")

        with pytest.raises(OSError):
            _flasher(loader).flash(path, backup=broken)
        assert loader.erases == 0
        assert loader.closed

    def test_verify_mismatch_raises_and_does_not_start(self, image):
        path, _ = image
        loader = FakeLoader()
        loader.corrupt_write = True
        with pytest.raises(HidIspVerifyError):
            _flasher(loader).flash(path)
        assert loader.go_address is None

    def test_changed_option_bytes_fail_the_install(self, image):
        path, _ = image
        loader = FakeLoader()
        loader.change_options_on_erase = True
        with pytest.raises(HidIspVerifyError, match="option bytes"):
            _flasher(loader).flash(path)
        assert loader.go_address is None

    def test_wrong_chip_is_refused_before_anything_is_read(self, image):
        path, _ = image
        loader = FakeLoader(chip_id=0x0440)
        with pytest.raises(HidIspProtocolError, match="0x0440"):
            _flasher(loader).flash(path)
        assert loader.erases == 0

    def test_read_protected_chip_is_refused_without_erasing(self, image):
        path, _ = image
        loader = FakeLoader()
        loader.locked = True
        with pytest.raises(HidIspProtocolError, match="read-protected"):
            _flasher(loader).flash(path)
        assert loader.erases == 0

    def test_image_into_the_config_region_is_refused(self, tmp_path):
        path = tmp_path / "big.bin"
        path.write_bytes(b"\x00" * (APP_REGION_END - FLASH_BASE + 1))
        loader = FakeLoader()
        with pytest.raises(ImageError, match="does not fit"):
            _flasher(loader).flash(str(path))
        assert loader.inbox == [] and loader.erases == 0

    def test_largest_application_image_is_accepted(self, tmp_path):
        path = tmp_path / "max.bin"
        path.write_bytes(b"\x5a" * (APP_REGION_END - FLASH_BASE))
        loader = FakeLoader(_sketch_flash())
        _flasher(loader).flash(str(path))
        assert loader.flash[APP_REGION_END - FLASH_BASE - 1] == 0x5A

    def test_image_not_at_flash_base_is_refused(self, tmp_path):
        path = tmp_path / "off.hex"
        path.write_text(
            ":020000040801F1\n:0400000001020304F2\n:00000001FF\n", encoding="ascii"
        )
        with pytest.raises(ImageError, match="starts at"):
            _flasher(FakeLoader()).flash(str(path))


class _FakeHid:
    def __init__(self, devices: list[dict], open_error: OSError | None = None) -> None:
        self.devices = devices
        self.open_error = open_error

    def enumerate(self, vid: int, pid: int) -> list[dict]:
        return list(self.devices)

    def device(self) -> _FakeHidDevice:
        return _FakeHidDevice(self.open_error)


class _FakeHidDevice:
    def __init__(self, open_error: OSError | None) -> None:
        self.open_error = open_error

    def open_path(self, path: bytes) -> None:
        if self.open_error is not None:
            raise self.open_error

    def set_nonblocking(self, value: bool) -> None:
        pass


def _backend(monkeypatch, name: str) -> types.ModuleType:
    """Put a stand-in hidapi backend module `name` in sys.modules."""
    module = types.ModuleType(name)
    monkeypatch.setitem(sys.modules, name, module)
    return module


class _ReadFailsAfterErase(FakeLoader):
    """A loader whose USB link drops after the mass erase."""

    def read(self, size: int, timeout_ms: int = 0) -> list[int]:
        if self.erases:
            raise OSError("read error")
        return super().read(size, timeout_ms)


class TestBackend:
    def test_linux_prefers_hidraw(self, monkeypatch):
        """The libusb `hid` backend needs root on Linux; hidraw does not."""
        monkeypatch.setattr(sys, "platform", "linux")
        hidraw = _backend(monkeypatch, "hidraw")
        _backend(monkeypatch, "hid")
        assert py32_hid_isp._require_hid() is hidraw

    def test_linux_falls_back_to_hid(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setitem(sys.modules, "hidraw", None)
        hid = _backend(monkeypatch, "hid")
        assert py32_hid_isp._require_hid() is hid

    @pytest.mark.parametrize("platform", ["win32", "darwin"])
    def test_other_platforms_use_hid(self, monkeypatch, platform):
        monkeypatch.setattr(sys, "platform", platform)
        _backend(monkeypatch, "hidraw")
        hid = _backend(monkeypatch, "hid")
        assert py32_hid_isp._require_hid() is hid


class TestDiscovery:
    def test_no_loader_explains_the_boot_jumper(self, monkeypatch):
        monkeypatch.setattr(py32_hid_isp, "_require_hid", lambda: _FakeHid([]))
        with pytest.raises(HidIspDeviceNotFoundError, match="BOOT jumper"):
            py32_hid_isp.open_loader()
        assert py32_hid_isp.loader_present() is False

    def test_two_loaders_are_refused(self, monkeypatch):
        monkeypatch.setattr(
            py32_hid_isp,
            "_require_hid",
            lambda: _FakeHid([{"path": b"a"}, {"path": b"b"}]),
        )
        with pytest.raises(HidIspDeviceNotFoundError, match="2 PY32"):
            py32_hid_isp.open_loader()

    def test_missing_hidapi_is_not_a_crash(self, monkeypatch):
        def missing():
            raise py32_hid_isp.HidapiMissingError("pip install 'hidapi>=0.14'")

        monkeypatch.setattr(py32_hid_isp, "_require_hid", missing)
        assert py32_hid_isp.loader_present() is False
        assert firmware.FirmwareManager._hid_isp_loader_ready() is False

    def test_missing_hidapi_outside_pipx_says_pip_install(self, monkeypatch, tmp_path):
        """hidapi installs with firestarter, so its absence is a broken install.
        The hint installs it into the running environment."""
        monkeypatch.setattr(sys, "prefix", str(tmp_path))
        monkeypatch.setitem(sys.modules, "hid", None)
        monkeypatch.setitem(sys.modules, "hidraw", None)
        with pytest.raises(py32_hid_isp.HidapiMissingError) as excinfo:
            py32_hid_isp._require_hid()
        message = str(excinfo.value)
        assert "pip install 'hidapi>=0.14'" in message
        assert "pipx" not in message
        assert isinstance(excinfo.value.__cause__, ImportError)

    def test_missing_hidapi_under_pipx_says_pipx_inject(self, monkeypatch, tmp_path):
        """Under pipx, `pip install` reaches the wrong environment."""
        venv = tmp_path / "firestarter"
        venv.mkdir()
        (venv / "pipx_metadata.json").write_text("{}")
        monkeypatch.setattr(sys, "prefix", str(venv))
        monkeypatch.setitem(sys.modules, "hid", None)
        monkeypatch.setitem(sys.modules, "hidraw", None)
        with pytest.raises(py32_hid_isp.HidapiMissingError) as excinfo:
            py32_hid_isp._require_hid()
        message = str(excinfo.value)
        assert "pipx inject firestarter 'hidapi>=0.14'" in message
        assert "pip install" not in message

    def test_loader_that_cannot_be_opened_on_linux_gives_the_udev_rule(
        self, monkeypatch
    ):
        monkeypatch.setattr(sys, "platform", "linux")
        fake = _FakeHid([{"path": b"/dev/hidraw4"}], OSError("open failed"))
        monkeypatch.setattr(py32_hid_isp, "_require_hid", lambda: fake)
        with pytest.raises(HidIspAccessError) as excinfo:
            py32_hid_isp.open_loader()
        message = str(excinfo.value)
        assert "/dev/hidraw4" in message and "open failed" in message
        assert 'ATTRS{idVendor}=="ffff", ATTRS{idProduct}=="0448"' in message
        assert "udevadm control --reload-rules" in message

    def test_loader_that_cannot_be_opened_elsewhere_has_no_udev_rule(self, monkeypatch):
        monkeypatch.setattr(sys, "platform", "win32")
        fake = _FakeHid([{"path": b"hid-0003:FFFF:0448"}], OSError("open failed"))
        monkeypatch.setattr(py32_hid_isp, "_require_hid", lambda: fake)
        with pytest.raises(HidIspAccessError) as excinfo:
            py32_hid_isp.open_loader()
        assert "udev" not in str(excinfo.value)
        assert "other program" in str(excinfo.value)

    def test_wiki_url_matches_firmware_module(self):
        assert py32_hid_isp.MICROPETAL_WIKI_URL == firmware.MICROPETAL_WIKI_URL


class TestFirmwareManagerInstall:
    def _manager(self, monkeypatch, tmp_path):
        fm = firmware.FirmwareManager.__new__(firmware.FirmwareManager)
        monkeypatch.setattr(firmware, "HOME_PATH", str(tmp_path))
        monkeypatch.setattr(firmware, "is_board_available", lambda board: True)
        return fm

    def test_install_saves_backup_and_succeeds(self, monkeypatch, tmp_path, image):
        path, payload = image
        loader = FakeLoader(_sketch_flash())
        monkeypatch.setattr(py32_hid_isp, "open_loader", lambda: (loader, "SER1"))
        fm = self._manager(monkeypatch, tmp_path)
        assert fm._install_with_hid_isp(path, "micropetal") is True
        backups = os.listdir(tmp_path / "backups")
        assert len(backups) == 1 and backups[0].startswith("micropetal-SER1-")
        assert (tmp_path / "backups" / backups[0]).read_bytes() == _sketch_flash()
        assert loader.flash[: len(payload)] == payload

    def test_install_error_becomes_firmware_operation_error(
        self, monkeypatch, tmp_path, image
    ):
        path, _ = image
        loader = FakeLoader()
        loader.corrupt_write = True
        monkeypatch.setattr(py32_hid_isp, "open_loader", lambda: (loader, "SER1"))
        fm = self._manager(monkeypatch, tmp_path)
        with pytest.raises(FirmwareOperationError, match="readback"):
            fm._install_with_hid_isp(path, "micropetal")

    def test_bad_image_becomes_firmware_operation_error(self, monkeypatch, tmp_path):
        """An image outside the application region is refused with the
        operator-facing message, not an uncaught ImageError."""
        hex_path = tmp_path / "firestarter_micropetal.hex"
        # One byte at 0x00000000: not at FLASH_BASE.
        hex_path.write_text(":0100000001FE\n:00000001FF\n")
        loader = FakeLoader(_sketch_flash())
        monkeypatch.setattr(py32_hid_isp, "open_loader", lambda: (loader, "SER1"))
        fm = self._manager(monkeypatch, tmp_path)
        with pytest.raises(FirmwareOperationError, match="starts at"):
            fm._install_with_hid_isp(str(hex_path), "micropetal")

    def test_beta_gate_refuses_on_stable(self, monkeypatch, tmp_path, image):
        path, _ = image
        fm = self._manager(monkeypatch, tmp_path)
        monkeypatch.setattr(firmware, "is_board_available", lambda board: False)
        with pytest.raises(FirmwareOperationError):
            fm._install_with_hid_isp(path, "micropetal")

    def test_unopenable_loader_is_not_reported_as_a_backup_failure(
        self, monkeypatch, tmp_path, image
    ):
        path, _ = image
        monkeypatch.setattr(sys, "platform", "linux")
        fake = _FakeHid([{"path": b"/dev/hidraw4"}], OSError("open failed"))
        monkeypatch.setattr(py32_hid_isp, "_require_hid", lambda: fake)
        fm = self._manager(monkeypatch, tmp_path)
        with pytest.raises(FirmwareOperationError) as excinfo:
            fm._install_with_hid_isp(path, "micropetal")
        message = str(excinfo.value)
        assert "flash backup" not in message
        assert "udev rule" in message

    def test_usb_error_after_erase_does_not_say_nothing_was_erased(
        self, monkeypatch, tmp_path, image
    ):
        path, _ = image
        loader = _ReadFailsAfterErase(_sketch_flash())
        monkeypatch.setattr(py32_hid_isp, "open_loader", lambda: (loader, "SER1"))
        fm = self._manager(monkeypatch, tmp_path)
        with pytest.raises(FirmwareOperationError) as excinfo:
            fm._install_with_hid_isp(path, "micropetal")
        message = str(excinfo.value)
        assert loader.erases == 1
        assert "USB error" in message and "read error" in message
        assert "nothing was erased" not in message
        assert loader.closed

    def test_backup_that_cannot_be_saved_stops_before_the_erase(
        self, monkeypatch, tmp_path, image
    ):
        path, _ = image
        (tmp_path / "backups").write_text("a file, not a directory")
        loader = FakeLoader(_sketch_flash())
        monkeypatch.setattr(py32_hid_isp, "open_loader", lambda: (loader, "SER1"))
        fm = self._manager(monkeypatch, tmp_path)
        with pytest.raises(
            FirmwareOperationError,
            match="Could not save the flash backup, nothing was erased",
        ):
            fm._install_with_hid_isp(path, "micropetal")
        assert loader.erases == 0
        assert loader.flash == bytearray(_sketch_flash())

    def test_unreadable_image_is_a_firmware_operation_error(
        self, monkeypatch, tmp_path
    ):
        loader = FakeLoader(_sketch_flash())
        monkeypatch.setattr(py32_hid_isp, "open_loader", lambda: (loader, "SER1"))
        fm = self._manager(monkeypatch, tmp_path)
        missing = str(tmp_path / "missing.hex")
        with pytest.raises(
            FirmwareOperationError, match="Could not read the firmware image"
        ):
            fm._install_with_hid_isp(missing, "micropetal")
        assert loader.erases == 0
