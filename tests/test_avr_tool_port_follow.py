"""avr_tool: the Leonardo bootloader port follow and the avrdude setup checks."""

import pytest

from firestarter import avr_tool
from firestarter.avr_tool import Avrdude, AvrdudeConfigNotFoundError


def _bare(port="/dev/ttyACM0", partno="atmega32u4") -> Avrdude:
    avrdude = Avrdude.__new__(Avrdude)
    avrdude.verbose = False
    avrdude.partno = partno
    avrdude.programmer_id = "avr109"
    avrdude.baud_rate = 57600
    avrdude.port = port
    avrdude.command = "/usr/bin/avrdude"
    avrdude.config = None
    avrdude.version = 8.3
    return avrdude


@pytest.fixture
def bus(monkeypatch):
    """A fake port list that changes on each poll, and a fake serial open."""
    states: list[set[str]] = []
    opened: list[tuple[str, int]] = []

    def port_names():
        return states.pop(0) if len(states) > 1 else states[0]

    class FakeSerial:
        def __init__(self, port, baudrate):
            opened.append((port, baudrate))

        def close(self):
            pass

    monkeypatch.setattr(avr_tool, "_port_names", port_names)
    monkeypatch.setattr(avr_tool.serial, "Serial", FakeSerial)
    monkeypatch.setattr(avr_tool, "_PORT_POLL_S", 0)
    monkeypatch.setattr(avr_tool, "_BOOTLOADER_PORT_WAIT_S", 0.05)
    monkeypatch.setattr(avr_tool, "_PORT_ACCESS_WAIT_S", 0)
    monkeypatch.setattr(avr_tool.os.path, "exists", lambda p: True)
    return states, opened


class TestTriggerReset:
    def test_follows_the_bootloader_to_a_new_port(self, bus):
        states, opened = bus
        states += [{"COM3"}, {"COM3"}, set(), {"COM4"}]
        avrdude = _bare("COM3")
        assert avrdude._trigger_reset() is True
        assert opened == [("COM3", 1200)]
        assert avrdude.port == "COM4"

    def test_same_name_after_the_port_went_away(self, bus):
        states, _ = bus
        states += [{"/dev/ttyACM0"}, set(), {"/dev/ttyACM0"}]
        avrdude = _bare()
        assert avrdude._trigger_reset() is True
        assert avrdude.port == "/dev/ttyACM0"

    def test_no_change_keeps_the_port(self, bus):
        states, _ = bus
        states += [{"/dev/ttyACM0"}]
        avrdude = _bare()
        assert avrdude._trigger_reset() is True
        assert avrdude.port == "/dev/ttyACM0"

    def test_open_failure(self, bus, monkeypatch):
        states, _ = bus
        states += [set()]

        def refuse(port, baudrate):
            raise OSError("busy")

        monkeypatch.setattr(avr_tool.serial, "Serial", refuse)
        assert _bare()._trigger_reset() is False

    def test_flash_uses_the_followed_port(self, bus, monkeypatch):
        states, _ = bus
        states += [{"COM3"}, {"COM3"}, {"COM3", "COM4"}]
        commands = []

        class FakePopen:
            returncode = 0

            def __init__(self, cmd, **kw):
                commands.append(cmd)

            def communicate(self, timeout=None):
                return b"", b"avrdude done"

        monkeypatch.setattr(avr_tool, "Popen", FakePopen)
        avrdude = _bare("COM3")
        avrdude.flash_firmware("fw.hex")
        (cmd,) = commands
        assert cmd[cmd.index("-P") + 1] == "COM4"


class TestSetup:
    def test_not_found_has_a_message(self, monkeypatch):
        monkeypatch.setattr(avr_tool, "which", lambda path: None)
        with pytest.raises(avr_tool.AvrdudeNotFoundError, match="not found"):
            _bare()._find_avrdude_path("/opt/avr")

    def test_unknown_version_does_not_crash(self, monkeypatch, tmp_path):
        exe = str(tmp_path / "bin" / "avrdude")
        monkeypatch.setattr(avr_tool, "which", lambda path: exe)
        monkeypatch.setattr(
            Avrdude, "_execute_command", lambda self, options, timeout=30: ("", 1)
        )
        avrdude = Avrdude("atmega328p", "arduino", 115200, "/dev/ttyACM0")
        assert avrdude.version is None
        assert avrdude.config is None

    def test_arduino_ide_conf_in_etc(self, tmp_path):
        conf = tmp_path / "etc" / "avrdude.conf"
        conf.parent.mkdir()
        conf.write_text("# conf")
        (tmp_path / "bin").mkdir()
        avrdude = _bare()
        avrdude.version = 6.3
        assert avrdude._configure_avrconf(str(tmp_path / "bin")) == conf

    def test_missing_conf_names_the_folder(self, tmp_path):
        avrdude = _bare()
        avrdude.version = 6.3
        with pytest.raises(AvrdudeConfigNotFoundError, match=str(tmp_path)):
            avrdude._configure_avrconf(str(tmp_path))


def test_with_port_rewrites_only_the_port_value():
    options = ["-p", "m32u4", "-P", "COM3", "-U", "flash:w:COM3.hex:i"]
    assert avr_tool._with_port(options, "COM3", "COM4") == [
        "-p",
        "m32u4",
        "-P",
        "COM4",
        "-U",
        "flash:w:COM3.hex:i",
    ]
    assert avr_tool._with_port(options, "COM3", "COM3") is options
