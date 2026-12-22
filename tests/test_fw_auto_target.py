"""`fw` finds the board to install on (manage_firmware_update(auto_target=True)).

The CLI sets auto_target. The board comes from the USB bus: a port with a
known identity, or a PY32 ROM loader. With several boards the operator is
asked; with no terminal the command names them and stops.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from firestarter import firmware, py32_hid_isp, usb_boards
from firestarter.constants import FLAG_FORCE
from firestarter.firmware import FirmwareManager

UNO = SimpleNamespace(
    device="/dev/ttyACM1",
    vid=0x2341,
    pid=0x0043,
    manufacturer="Arduino",
    description="Arduino Uno",
    product=None,
)
LEONARDO = SimpleNamespace(
    device="/dev/ttyACM2",
    vid=0x2341,
    pid=0x8036,
    manufacturer="Arduino",
    description="Arduino Leonardo",
    product=None,
)
MICROPETAL = SimpleNamespace(
    device="/dev/ttyACM0",
    vid=0x1209,
    pid=0x0001,
    manufacturer="Firestarter",
    description="Firestarter PY32F071",
    product="Firestarter PY32F071",
)


class _Stdin:
    def __init__(self, tty):
        self.tty = tty

    def isatty(self):
        return self.tty


class Rig:
    """A FirmwareManager with the bus, the network and the flashers faked."""

    def __init__(self, monkeypatch, ports=(), loaders=0, tty=True, typed_port=False):
        monkeypatch.setattr("firestarter.__version__", "3.3.0b20")
        monkeypatch.setattr(usb_boards, "_comports", lambda: list(ports))
        monkeypatch.setattr(usb_boards, "_loader_count", lambda: loaders)
        monkeypatch.setattr(py32_hid_isp, "loader_count", lambda: loaders)
        monkeypatch.setattr(firmware.sys, "stdin", _Stdin(tty))

        self.config = MagicMock()
        self.config.is_transient.side_effect = lambda key: typed_port
        self.config.get_value.return_value = None
        self.fm = FirmwareManager(config_manager=self.config)

        self.identity = (None, None, None)
        self.checked: list[dict] = []
        self.detected: list[tuple] = []
        self.detect_result = None
        self.installed: list[dict] = []
        self.asked: list[str] = []
        self.answers: list = []
        self.avrdude = "/usr/bin/avrdude"

        def check(**kw):
            self.checked.append(kw)
            return self.identity

        def detect(port, *a, kind=None, **k):
            self.detected.append((port, kind))
            return self.detect_result and (*self.detect_result, port)

        def ask(prompt, **kw):
            self.asked.append(prompt)
            return self.answers.pop(0)

        monkeypatch.setattr(self.fm, "check_current_firmware", check)
        monkeypatch.setattr(firmware, "detect_avr_board", detect)
        monkeypatch.setattr(
            self.fm,
            "fetch_release_info",
            lambda board="uno", **kw: ("3.3.0b21", f"https://x/{board}.hex"),
        )
        monkeypatch.setattr(self.fm, "_download_firmware_file", lambda url: "/tmp/f")
        monkeypatch.setattr(
            self.fm,
            "_install_firmware",
            lambda **kw: self.installed.append(kw) or True,
        )
        monkeypatch.setattr(self.fm, "_ensure_avrdude", lambda override: self.avrdude)
        monkeypatch.setattr(firmware.Confirm, "ask", ask)
        monkeypatch.setattr(firmware.IntPrompt, "ask", ask)

    def run(self, **kw):
        kw.setdefault("board_override", "uno")
        return self.fm.manage_firmware_update(auto_target=True, **kw)


class TestLoader:
    def test_loader_alone_installs_the_micropetal_with_no_board_flag(self, monkeypatch):
        rig = Rig(monkeypatch, loaders=1)
        assert rig.run(install_flag=True) is True
        assert rig.checked == [] and rig.detected == []
        (install,) = rig.installed
        assert install["board"] == "micropetal"
        assert install["touch_port"] is None

    def test_stable_cli_installs_on_the_loader(self, monkeypatch):
        """The MicroPetal is a stable board: a stable CLI uses the loader too."""
        rig = Rig(monkeypatch, loaders=1)
        monkeypatch.setattr("firestarter.__version__", "3.3.0")
        monkeypatch.setattr(
            rig.fm,
            "fetch_release_info",
            lambda board="uno", **kw: ("3.3.0", f"https://x/{board}.hex"),
        )
        assert rig.run(install_flag=True) is True
        assert rig.installed[0]["board"] == "micropetal"

    def test_cli_ignores_the_loader_while_the_board_is_beta_only(
        self, monkeypatch, caplog
    ):
        rig = Rig(monkeypatch, loaders=1)
        monkeypatch.setattr("firestarter.channel.BETA_ONLY_BOARDS", ("micropetal",))
        monkeypatch.setattr("firestarter.__version__", "3.3.0")
        with caplog.at_level("ERROR"):
            assert rig.run(install_flag=True) is False
        assert rig.installed == []
        assert "No programmer was found" in caplog.text
        assert "MicroPetal" not in caplog.text

    def test_explicit_avr_board_ignores_the_loader(self, monkeypatch, caplog):
        rig = Rig(monkeypatch, loaders=1)
        with caplog.at_level("ERROR"):
            ok = rig.run(install_flag=True, board_override="uno", board_explicit=True)
        assert ok is False and rig.installed == []
        assert "No programmer was found" in caplog.text

    def test_bare_fw_on_the_loader_offers_the_install(self, monkeypatch):
        rig = Rig(monkeypatch, loaders=1)
        rig.answers = [True]
        assert rig.run() is True
        assert "bootloader" in rig.asked[0]
        assert rig.installed[0]["board"] == "micropetal"


class TestOneArduino:
    def test_fresh_uno_installs_with_no_flags(self, monkeypatch):
        rig = Rig(monkeypatch, ports=[UNO])
        rig.detect_result = ("uno", "1e950f")
        assert rig.run(install_flag=True) is True
        assert rig.checked == [
            {"preferred_port": "/dev/ttyACM1", "flags": 0, "restrict_to_port": True}
        ]
        assert rig.detected == [("/dev/ttyACM1", usb_boards.KIND_UNO)]
        (install,) = rig.installed
        assert install["board"] == "uno"
        assert install["target_port"] == "/dev/ttyACM1"
        assert install["avrdude_path_override"] == "/usr/bin/avrdude"

    def test_no_avrdude_stops_before_the_probe(self, monkeypatch):
        rig = Rig(monkeypatch, ports=[LEONARDO])
        rig.avrdude = None
        assert rig.run(install_flag=True) is False
        assert rig.detected == [] and rig.installed == []

    def test_bare_fw_offers_the_install(self, monkeypatch):
        rig = Rig(monkeypatch, ports=[LEONARDO])
        rig.detect_result = ("leonardo", "1e9587")
        rig.answers = [True]
        assert rig.run() is True
        assert "No Firestarter firmware answered on /dev/ttyACM2" in rig.asked[0]
        assert rig.installed[0]["board"] == "leonardo"

    def test_bare_fw_declined_installs_nothing(self, monkeypatch):
        rig = Rig(monkeypatch, ports=[LEONARDO])
        rig.answers = [False]
        assert rig.run() is True
        assert rig.installed == [] and rig.detected == []

    def test_bare_fw_without_a_terminal_keeps_the_old_error(self, monkeypatch, caplog):
        rig = Rig(monkeypatch, ports=[LEONARDO], tty=False)
        with caplog.at_level("ERROR"):
            assert rig.run() is False
        assert rig.asked == []
        assert "Could not determine current firmware version" in caplog.text

    def test_identified_board_is_updated_on_its_port(self, monkeypatch):
        rig = Rig(monkeypatch, ports=[UNO])
        rig.identity = ("/dev/ttyACM1", "3.3.0b20", "uno")
        assert rig.run(install_flag=True) is True
        assert rig.detected == []
        assert rig.installed[0]["board"] == "uno"


class TestPorts:
    def test_remembered_port_that_is_gone_is_not_used(self, monkeypatch, caplog):
        rig = Rig(monkeypatch)
        with caplog.at_level("ERROR"):
            ok = rig.run(install_flag=True, port_override="/dev/ttyACM0")
        assert ok is False
        assert rig.checked == [] and rig.detected == []
        assert "No programmer was found" in caplog.text

    def test_typed_port_is_obeyed_without_a_question(self, monkeypatch):
        rig = Rig(monkeypatch, ports=[UNO, LEONARDO], typed_port=True)
        rig.detect_result = ("leonardo", "1e9587")
        assert rig.run(install_flag=True, port_override="/dev/ttyACM2") is True
        assert rig.asked == []
        assert rig.checked[0]["preferred_port"] == "/dev/ttyACM2"
        assert rig.checked[0]["restrict_to_port"] is True

    def test_remembered_port_with_no_known_identity_stays_a_candidate(
        self, monkeypatch
    ):
        odd = SimpleNamespace(
            device="/dev/ttyACM7",
            vid=0x1234,
            pid=1,
            manufacturer="Acme",
            description="Acme",
            product=None,
        )
        rig = Rig(monkeypatch, ports=[odd])
        rig.detect_result = ("uno", "1e950f")
        assert rig.run(install_flag=True, port_override="/dev/ttyACM7") is True
        assert rig.installed[0]["target_port"] == "/dev/ttyACM7"


class TestSeveralBoards:
    def test_the_operator_chooses(self, monkeypatch, caplog):
        rig = Rig(monkeypatch, ports=[UNO, LEONARDO], loaders=1)
        rig.answers = [2]
        rig.detect_result = ("leonardo", "1e9587")
        with caplog.at_level("INFO"):
            assert rig.run(install_flag=True) is True
        assert rig.asked == ["Install the firmware on which board?"]
        assert "1) /dev/ttyACM1  Arduino Uno" in caplog.text
        assert "3) MicroPetal Uno (bootloader)" in caplog.text
        assert rig.checked[0]["preferred_port"] == "/dev/ttyACM2"
        assert rig.checked[0]["restrict_to_port"] is True
        assert rig.installed[0]["board"] == "leonardo"

    def test_choosing_the_loader_goes_to_the_hid_install(self, monkeypatch):
        rig = Rig(monkeypatch, ports=[UNO], loaders=1)
        rig.answers = [2]
        assert rig.run(install_flag=True) is True
        assert rig.checked == []
        assert rig.installed[0]["board"] == "micropetal"

    def test_remembered_port_is_the_default(self, monkeypatch):
        rig = Rig(monkeypatch, ports=[UNO, LEONARDO])
        defaults = []

        def ask(prompt, default=None, **kw):
            defaults.append(default)
            return default

        monkeypatch.setattr(firmware.IntPrompt, "ask", ask)
        rig.identity = ("/dev/ttyACM2", "3.3.0b21", "leonardo")
        assert rig.run(port_override="/dev/ttyACM2") is True
        assert defaults == [2]

    def test_no_terminal_names_the_boards_and_stops(self, monkeypatch, caplog):
        rig = Rig(monkeypatch, ports=[UNO, MICROPETAL], tty=False)
        with caplog.at_level("ERROR"):
            assert rig.run(install_flag=True) is False
        assert rig.checked == [] and rig.installed == []
        assert "/dev/ttyACM0  Firestarter PY32F071" in caplog.text
        assert "/dev/ttyACM1  Arduino Uno" in caplog.text
        assert "--port" in caplog.text

    def test_explicit_micropetal_keeps_only_micropetal_targets(self, monkeypatch):
        rig = Rig(monkeypatch, ports=[UNO, MICROPETAL])
        rig.identity = ("/dev/ttyACM0", "3.3.2b6", "micropetal")
        monkeypatch.setattr(
            firmware.FirmwareManager,
            "_hid_isp_loader_ready",
            staticmethod(lambda touch=False: True),
        )
        ok = rig.run(
            install_flag=True,
            board_override="micropetal",
            board_explicit=True,
            flags=FLAG_FORCE,
        )
        assert ok is True and rig.asked == []
        assert rig.checked[0]["preferred_port"] == "/dev/ttyACM0"
        assert rig.installed[0]["touch_port"] == "/dev/ttyACM0"


def test_legacy_micropetal_name_gets_the_jumper_steps(monkeypatch, caplog):
    """An early image reports `micropetal_uno` and has no ROM touch."""
    rig = Rig(monkeypatch, ports=[MICROPETAL])
    rig.identity = ("/dev/ttyACM0", "3.3.2b2", "micropetal_uno")
    with caplog.at_level("ERROR"):
        assert rig.run(install_flag=True) is False
    assert rig.installed == [] and rig.detected == []
    assert "BOOT jumper" in caplog.text


class TestEnsureAvrdude:
    @pytest.fixture
    def fm(self, monkeypatch):
        monkeypatch.setattr(firmware.sys, "stdin", _Stdin(True))
        config = MagicMock()
        config.get_value.return_value = None
        return FirmwareManager(config_manager=config)

    def test_found_path_is_remembered(self, fm, monkeypatch):
        monkeypatch.setattr(firmware.avrdude_fetch, "find_avrdude", lambda p: "/a")
        assert fm._ensure_avrdude(None) == "/a"
        fm.config_manager.set_value.assert_called_once_with("avrdude-path", "/a")

    def test_download_after_yes(self, fm, monkeypatch):
        monkeypatch.setattr(firmware.avrdude_fetch, "find_avrdude", lambda p: None)
        monkeypatch.setattr(
            firmware.avrdude_fetch, "asset_for_platform", lambda: ("a.zip", "0")
        )
        monkeypatch.setattr(firmware.avrdude_fetch, "download_avrdude", lambda: "/d")
        prompts = []
        monkeypatch.setattr(
            firmware.Confirm, "ask", lambda p, default: prompts.append(default) or True
        )
        assert fm._ensure_avrdude(None) == "/d"
        assert prompts == [False]  # the download is never the default
        fm.config_manager.set_value.assert_called_once_with("avrdude-path", "/d")

    def test_no_download_after_no(self, fm, monkeypatch, caplog):
        monkeypatch.setattr(firmware.avrdude_fetch, "find_avrdude", lambda p: None)
        monkeypatch.setattr(
            firmware.avrdude_fetch, "asset_for_platform", lambda: ("a.zip", "0")
        )
        monkeypatch.setattr(
            firmware.avrdude_fetch,
            "download_avrdude",
            lambda: pytest.fail("downloaded after no"),
        )
        monkeypatch.setattr(firmware.Confirm, "ask", lambda p, default: False)
        with caplog.at_level("ERROR"):
            assert fm._ensure_avrdude(None) is None
        assert "To get avrdude" in caplog.text

    def test_no_terminal_no_download(self, fm, monkeypatch):
        monkeypatch.setattr(firmware.sys, "stdin", _Stdin(False))
        monkeypatch.setattr(firmware.avrdude_fetch, "find_avrdude", lambda p: None)
        monkeypatch.setattr(
            firmware.Confirm, "ask", lambda *a, **k: pytest.fail("asked")
        )
        assert fm._ensure_avrdude(None) is None


def test_silent_micropetal_port_gets_the_jumper_steps(monkeypatch, caplog):
    """A Firestarter USB identity with no answer is a MicroPetal, never an AVR:
    no avrdude, no probe, the jumper steps."""
    rig = Rig(monkeypatch, ports=[MICROPETAL])
    monkeypatch.setattr(
        rig.fm, "_ensure_avrdude", lambda o: pytest.fail("avrdude for a PY32")
    )
    with caplog.at_level("ERROR"):
        assert rig.run(install_flag=True) is False
    assert rig.detected == [] and rig.installed == []
    assert "BOOT jumper" in caplog.text
