"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The MicroPetal Uno firmware install, seen from `FirmwareManager`: the board ->
method routing, the release asset names, the beta-channel gate, the install
without a serial port, and the image loader it uses (`py32_image`).

The USB-HID transfer itself is tested against a simulated ROM loader in
tests/test_py32_hid_isp.py.
"""

from unittest.mock import MagicMock

import pytest

from firestarter import channel, firmware, py32_hid_isp
from firestarter.exceptions import FirmwareOperationError
from firestarter.firmware import FirmwareManager
from firestarter.py32_image import (
    FLASH_BASE,
    ImageError,
    load_image,
    parse_intel_hex,
)

# Intel HEX parsing


class TestIntelHex:
    def test_parses_data_records_at_flash_base(self):
        text = "\n".join(
            [
                ":020000040800F2",  # extended linear address -> 0x0800
                ":04000000DEADBEEFC4",  # 4 bytes at 0x08000000
                ":00000001FF",  # EOF
            ]
        )
        base, payload = parse_intel_hex(text)
        assert base == 0x08000000
        assert payload == bytes.fromhex("DEADBEEF")

    def test_pads_gaps_with_erased_flash_value(self):
        text = "\n".join(
            [
                ":0100000001FE",  # 0x01 at 0x0000
                ":0100040005F6",  # 0x05 at 0x0004
                ":00000001FF",
            ]
        )
        base, payload = parse_intel_hex(text)
        assert base == 0
        assert payload == bytes([0x01, 0xFF, 0xFF, 0xFF, 0x05])

    def test_rejects_bad_checksum(self):
        with pytest.raises(ImageError, match="checksum"):
            parse_intel_hex(":0100000001FF\n:00000001FF\n")

    def test_rejects_file_without_data_records(self):
        with pytest.raises(ImageError, match="no data records"):
            parse_intel_hex(":00000001FF\n")

    def test_raw_binary_loads_at_flash_base(self, tmp_path):
        target = tmp_path / "firestarter_micropetal.bin"
        target.write_bytes(b"\x01\x02\x03\x04")
        base, payload = load_image(str(target))
        assert base == FLASH_BASE
        assert payload == b"\x01\x02\x03\x04"

    def test_empty_binary_is_rejected(self, tmp_path):
        target = tmp_path / "empty.bin"
        target.write_bytes(b"")
        with pytest.raises(ImageError, match="empty"):
            load_image(str(target))


# Board routing and release assets


class TestBoardRouting:
    @pytest.mark.parametrize(
        ("board", "expected"),
        [
            ("uno", firmware.FLASH_METHOD_AVRDUDE),
            ("uno328pb", firmware.FLASH_METHOD_AVRDUDE),
            ("leonardo", firmware.FLASH_METHOD_AVRDUDE),
            ("LEONARDO", firmware.FLASH_METHOD_AVRDUDE),
            ("micropetal", firmware.FLASH_METHOD_HID_ISP),
            ("MICROPETAL", firmware.FLASH_METHOD_HID_ISP),
            # Retired board ids fall through to the AVR default; no CLI path
            # offers them.
            ("py32f071", firmware.FLASH_METHOD_AVRDUDE),
            ("micropetal_uno", firmware.FLASH_METHOD_AVRDUDE),
            ("some-future-avr", firmware.FLASH_METHOD_AVRDUDE),
            (None, firmware.FLASH_METHOD_AVRDUDE),
        ],
    )
    def test_flash_method_per_board(self, board, expected):
        assert firmware.flash_method(board) == expected

    def test_avr_asset_name_is_unchanged(self):
        assert firmware.asset_candidates("uno") == ["firestarter_uno.hex"]
        assert firmware._asset_label("uno") == "'firestarter_uno.hex'"

    def test_usb_board_prefers_hex_and_accepts_bin(self):
        # .hex is what the firmware release publishes (same convention as the AVR
        # boards) and carries its own load address; .bin is the local-build escape
        # hatch.
        assert firmware.asset_candidates("micropetal") == [
            "firestarter_micropetal.hex",
            "firestarter_micropetal.bin",
        ]

    def test_asset_pick_prefers_hex_for_usb_board(self):
        assets = [
            {"name": "firestarter_micropetal.bin", "browser_download_url": "bin-url"},
            {"name": "firestarter_micropetal.hex", "browser_download_url": "hex-url"},
        ]
        assert firmware._pick_asset(assets, "micropetal") == "hex-url"

    def test_asset_pick_falls_back_to_bin_for_usb_board(self):
        assets = [
            {"name": "firestarter_micropetal.bin", "browser_download_url": "bin-url"}
        ]
        assert firmware._pick_asset(assets, "micropetal") == "bin-url"

    def test_asset_pick_ignores_other_boards(self):
        assets = [{"name": "firestarter_leonardo.hex", "browser_download_url": "u"}]
        assert firmware._pick_asset(assets, "uno") is None


class TestBetaChannelGate:
    """The beta-only board gate. The MicroPetal graduated to stable, so the
    gate tests use a stand-in board name in `BETA_ONLY_BOARDS`.

    The channel is the app's own version — a PEP 440 pre-release means a beta
    build, the same predicate `_resolve_fw_channel` uses to pick the pre channel.
    """

    @pytest.mark.parametrize(
        ("version", "expected"),
        [
            ("3.0.0b13", True),  # beta channel
            ("3.0.0rc1", True),  # release candidate
            ("2.0.7_dev", True),  # dev checkout must keep the feature
            ("3.0.0", False),  # stable — merged to main
            ("3.1.4", False),
            ("not-a-version", False),  # unparseable fails CLOSED
        ],
    )
    def test_prerelease_detection(self, monkeypatch, version, expected):
        import firestarter as _pkg

        monkeypatch.setattr(_pkg, "__version__", version)
        assert channel.is_prerelease_build() is expected

    def test_micropetal_is_offered_on_stable(self, monkeypatch):
        """The MicroPetal graduated: a stable build offers it."""
        monkeypatch.setattr(channel, "is_prerelease_build", lambda: False)
        assert "micropetal" not in channel.BETA_ONLY_BOARDS
        assert channel.available_boards(
            ("uno", "uno328pb", "leonardo", "micropetal")
        ) == ["uno", "uno328pb", "leonardo", "micropetal"]

    def test_beta_only_board_hidden_from_choices_on_stable(self, monkeypatch):
        monkeypatch.setattr(channel, "BETA_ONLY_BOARDS", ("newboard",))
        monkeypatch.setattr(channel, "is_prerelease_build", lambda: False)
        assert channel.available_boards(("uno", "micropetal", "newboard")) == [
            "uno",
            "micropetal",
        ]

    def test_beta_only_board_present_on_beta(self, monkeypatch):
        monkeypatch.setattr(channel, "BETA_ONLY_BOARDS", ("newboard",))
        monkeypatch.setattr(channel, "is_prerelease_build", lambda: True)
        assert "newboard" in channel.available_boards(("uno", "newboard"))

    def test_board_present_in_choices_on_beta(self, monkeypatch):
        monkeypatch.setattr(channel, "is_prerelease_build", lambda: True)
        assert "micropetal" in channel.available_boards(
            ("uno", "uno328pb", "leonardo", "micropetal")
        )

    def test_avr_boards_are_never_gated(self, monkeypatch):
        monkeypatch.setattr(channel, "is_prerelease_build", lambda: False)
        for board in ("uno", "uno328pb", "leonardo"):
            assert channel.is_board_available(board) is True

    def test_hid_isp_install_refused_on_stable(self, monkeypatch):
        """The service layer refuses too — the gate is not CLI-only."""
        monkeypatch.setattr(firmware, "is_board_available", lambda board: False)
        fm = FirmwareManager(config_manager=MagicMock())
        with pytest.raises(FirmwareOperationError, match="pre-release builds only"):
            fm._install_with_hid_isp("/tmp/fw.hex", "micropetal")

    def test_avr_install_untouched_by_the_gate_on_stable(self, monkeypatch):
        """A stable build must still flash AVR boards exactly as before."""
        monkeypatch.setattr(channel, "is_prerelease_build", lambda: False)
        fm = FirmwareManager(config_manager=MagicMock())
        called = {}

        def fake_avrdude(**kwargs):
            called["board"] = kwargs["board"]
            return True

        monkeypatch.setattr(fm, "_install_with_avrdude", fake_avrdude)
        assert (
            fm._install_firmware(
                hex_file_path="/tmp/fw.hex",
                board="leonardo",
                avrdude_path_override=None,
                avrdude_config_override=None,
                target_port="/dev/ttyACM0",
            )
            is True
        )
        assert called["board"] == "leonardo"


class TestMicroPetalHidIspInstall:
    """The MicroPetal Uno installs over the PY32 ROM USB-HID loader. In the
    loader it exposes no serial port, so the install must not need one."""

    @pytest.fixture(autouse=True)
    def _prerelease_cli(self, monkeypatch):
        monkeypatch.setattr("firestarter.__version__", "3.3.0b20")

    # TOUCH: firmware with the ROM touch; RELEASE: a newer release of it.
    TOUCH, RELEASE = "3.3.2b6", "3.3.2b7"
    RUNNING = ("/dev/ttyACM0", TOUCH, "micropetal")

    def _manager(self, monkeypatch, identity, loader_ready=True, release="3.3.0b12"):
        fm = FirmwareManager(config_manager=MagicMock())
        monkeypatch.setattr(fm, "check_current_firmware", lambda *a, **kw: identity)
        monkeypatch.setattr(
            fm, "fetch_release_info", lambda **kw: (release, "http://x/fw.hex")
        )
        monkeypatch.setattr(
            py32_hid_isp, "loader_count", lambda: 1 if loader_ready else 0
        )
        monkeypatch.setattr(fm, "_download_firmware_file", lambda url: "/tmp/fw.hex")
        monkeypatch.setattr(
            fm, "_install_with_avrdude", lambda **kw: pytest.fail("avrdude attempted")
        )
        self.installed: list[tuple] = []
        self.touch_ports: list[str | None] = []

        def install(path, board, touch_port=None):
            self.installed.append((path, board))
            self.touch_ports.append(touch_port)
            return True

        monkeypatch.setattr(fm, "_install_with_hid_isp", install)
        return fm

    @pytest.mark.parametrize(
        ("install_flag", "flags"), [(True, 0), (False, firmware.FLAG_FORCE)]
    )
    def test_board_in_loader_installs_without_a_port(
        self, monkeypatch, install_flag, flags
    ):
        fm = self._manager(monkeypatch, (None, None, None))
        ok = fm.manage_firmware_update(
            install_flag=install_flag,
            flags=flags,
            board_override="micropetal",
            board_explicit=True,
        )
        assert ok is True
        assert self.installed == [("/tmp/fw.hex", "micropetal")]

    def test_no_loader_is_refused_before_the_download(self, monkeypatch, caplog):
        fm = self._manager(monkeypatch, (None, None, None), loader_ready=False)
        monkeypatch.setattr(
            fm, "_download_firmware_file", lambda url: pytest.fail("downloaded")
        )
        ok = fm.manage_firmware_update(
            install_flag=True, board_override="micropetal", board_explicit=True
        )
        assert ok is False
        assert self.installed == []

    def test_version_check_reports_up_to_date(self, monkeypatch, caplog):
        fm = self._manager(monkeypatch, ("/dev/ttyACM0", "3.3.0b12", "micropetal"))
        with caplog.at_level("INFO"):
            assert fm.manage_firmware_update() is True
        assert "already up to date" in caplog.text

    @pytest.mark.parametrize(("answer", "expected"), [(True, 1), (False, 0)])
    def test_update_available_prompts_and_installs_through_the_touch(
        self, monkeypatch, answer, expected
    ):
        fm = self._manager(
            monkeypatch, self.RUNNING, loader_ready=False, release=self.RELEASE
        )
        prompts: list[str] = []
        monkeypatch.setattr(
            firmware.Confirm,
            "ask",
            lambda prompt, **kw: prompts.append(prompt) or answer,
        )
        assert fm.manage_firmware_update() is True
        assert len(prompts) == 1 and self.RELEASE in prompts[0]
        assert len(self.installed) == expected
        assert self.touch_ports == ["/dev/ttyACM0"] * expected

    def test_install_on_a_running_board_uses_the_touch(self, monkeypatch):
        fm = self._manager(
            monkeypatch, self.RUNNING, loader_ready=False, release=self.RELEASE
        )
        assert fm.manage_firmware_update(install_flag=True) is True
        assert self.installed == [("/tmp/fw.hex", "micropetal")]
        assert self.touch_ports == ["/dev/ttyACM0"]

    def test_firmware_without_the_touch_gets_the_jumper_steps_at_once(
        self, monkeypatch, caplog
    ):
        old = ("/dev/ttyACM0", "3.3.2b5", "micropetal")
        fm = self._manager(monkeypatch, old, loader_ready=False, release=self.RELEASE)
        monkeypatch.setattr(
            firmware.Confirm, "ask", lambda *a, **kw: pytest.fail("prompted")
        )
        monkeypatch.setattr(
            fm, "_download_firmware_file", lambda url: pytest.fail("downloaded")
        )
        with caplog.at_level("INFO"):
            assert fm.manage_firmware_update() is True
            assert fm.manage_firmware_update(install_flag=True) is False
        assert "BOOT jumper" in caplog.text
        assert self.installed == []

    @pytest.mark.parametrize("install_flag", [True, False])
    def test_a_loader_already_attached_is_another_board(
        self, monkeypatch, caplog, install_flag
    ):
        """With a running board identified, a loader on the bus is a second
        board: never flash it with the identified board's image."""
        fm = self._manager(
            monkeypatch, self.RUNNING, loader_ready=True, release=self.RELEASE
        )
        monkeypatch.setattr(firmware.Confirm, "ask", lambda *a, **kw: True)
        monkeypatch.setattr(
            fm, "_download_firmware_file", lambda url: pytest.fail("downloaded")
        )
        assert fm.manage_firmware_update(install_flag=install_flag) is False
        assert "already attached" in caplog.text
        assert self.installed == []

    def test_prompt_path_checks_hidapi_before_the_download(self, monkeypatch):
        fm = self._manager(monkeypatch, self.RUNNING, release=self.RELEASE)

        def missing():
            raise py32_hid_isp.HidapiMissingError("pip install hidapi")

        monkeypatch.setattr(py32_hid_isp, "loader_count", missing)
        monkeypatch.setattr(firmware.Confirm, "ask", lambda *a, **kw: True)
        monkeypatch.setattr(
            fm, "_download_firmware_file", lambda url: pytest.fail("downloaded")
        )
        assert fm.manage_firmware_update() is False
        assert self.installed == []

    def test_downloaded_image_is_removed_when_the_install_raises(
        self, monkeypatch, tmp_path
    ):
        fm = self._manager(
            monkeypatch, self.RUNNING, loader_ready=False, release=self.RELEASE
        )
        hex_file = tmp_path / "fw.hex"
        hex_file.write_text(":00000001FF\n")
        monkeypatch.setattr(fm, "_download_firmware_file", lambda url: str(hex_file))

        def fail(*a, **kw):
            raise FirmwareOperationError("touch failed")

        monkeypatch.setattr(fm, "_install_with_hid_isp", fail)
        with pytest.raises(FirmwareOperationError):
            fm.manage_firmware_update(install_flag=True)
        assert not hex_file.exists()

    @pytest.mark.parametrize(
        ("version", "expected"),
        [
            ("3.3.2b5", False),
            ("3.3.1", False),
            ("3.3.2b6.dev8", True),
            ("3.3.2", True),
            (None, False),
            ("not-a-version", False),
        ],
    )
    def test_rom_touch_firmware_versions(self, version, expected):
        assert firmware.has_rom_touch(version) is expected

    def test_install_from_the_loader_sends_no_touch(self, monkeypatch):
        fm = self._manager(monkeypatch, (None, None, None))
        assert (
            fm.manage_firmware_update(
                install_flag=True, board_override="micropetal", board_explicit=True
            )
            is True
        )
        assert self.touch_ports == [None]

    def test_port_without_an_identity_is_never_touched(self, monkeypatch):
        """A --port alone is not a MicroPetal: the touch resets a Leonardo."""
        fm = self._manager(monkeypatch, (None, None, None), loader_ready=False)
        monkeypatch.setattr(
            fm, "_download_firmware_file", lambda url: pytest.fail("downloaded")
        )
        assert (
            fm.manage_firmware_update(
                install_flag=True,
                port_override="/dev/ttyACM0",
                board_override="micropetal",
                board_explicit=True,
            )
            is False
        )
        assert self.installed == []

    def test_library_install_call_routes_to_hid_isp(self, monkeypatch):
        fm = self._manager(monkeypatch, (None, None, None))
        assert fm._install_firmware(
            hex_file_path="/tmp/fw.hex",
            board="micropetal",
            avrdude_path_override=None,
            avrdude_config_override=None,
            target_port="/dev/ttyACM0",
        )
        assert self.installed == [("/tmp/fw.hex", "micropetal")]

    def test_avr_board_still_requires_a_port(self, monkeypatch):
        fm = self._manager(monkeypatch, (None, None, None))
        assert (
            fm.manage_firmware_update(install_flag=True, board_override="uno") is False
        )
        assert self.installed == []

    def test_explicit_board_conflicting_with_attached_board_is_refused(
        self, monkeypatch
    ):
        """Regression guard: --board must not be silently overridden.

        A live Leonardo once got flashed by an install for another board,
        because the detected board won over --board.
        """
        fm = self._manager(monkeypatch, ("/dev/ttyACM0", "3.3.0b11", "leonardo"))
        monkeypatch.setattr(
            fm,
            "_install_firmware",
            lambda **kw: pytest.fail("installed despite a board conflict"),
        )
        assert (
            fm.manage_firmware_update(
                install_flag=True, board_override="micropetal", board_explicit=True
            )
            is False
        )

    def test_default_board_still_yields_to_detection(self, monkeypatch):
        """The default --board=uno must keep deferring to the detected board."""
        fm = self._manager(monkeypatch, ("/dev/ttyACM0", "3.3.0b12", "leonardo"))
        # Up to date and not forced: returns True without installing.
        monkeypatch.setattr(
            fm, "_install_firmware", lambda **kw: pytest.fail("should not install")
        )
        assert (
            fm.manage_firmware_update(install_flag=True, board_override="uno") is True
        )

    def test_avr_path_is_not_routed_to_hid_isp(self, monkeypatch):
        fm = FirmwareManager(config_manager=MagicMock())
        called = {}

        def fake_avrdude(**kwargs):
            called["avrdude"] = kwargs
            return True

        monkeypatch.setattr(fm, "_install_with_avrdude", fake_avrdude)
        monkeypatch.setattr(
            fm,
            "_install_with_hid_isp",
            lambda *a, **kw: pytest.fail("USB-HID used for AVR"),
        )
        assert (
            fm._install_firmware(
                hex_file_path="/tmp/fw.hex",
                board="leonardo",
                avrdude_path_override=None,
                avrdude_config_override=None,
                target_port="/dev/ttyACM0",
            )
            is True
        )
        assert called["avrdude"]["board"] == "leonardo"
