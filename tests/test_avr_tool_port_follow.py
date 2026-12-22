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


LEO = "3-7.4"  # the USB location of the Leonardo
UNO = "3-7.1"
OTHER = "3-7.2"  # the USB location of a second Leonardo


class _Port:
    def __init__(self, device, location, vid=None, pid=None):
        self.device = device
        self.location = f"{location}:1.0" if location else None
        self.vid = vid
        self.pid = pid


# A state value with a USB identity: (location, vid, pid).
def boot(location):
    return (location, 0x2341, 0x0036)


def sketch(location):
    return (location, 0x2341, 0x8036)


def bridge(location):
    return (location, 0x1A86, 0x7523)


def _make_port(device, value):
    if isinstance(value, tuple):
        return _Port(device, *value)
    return _Port(device, value)


@pytest.fixture
def bus(monkeypatch):
    """A fake pyserial port list that changes on each poll, and a fake open.

    Each state is a dict port -> USB location (or a (location, vid, pid)
    tuple), or an exception that the listing raises (pyserial does that while
    a device re-enumerates).
    """
    states: list = []
    opened: list[tuple[str, int]] = []

    def comports():
        state = states.pop(0) if len(states) > 1 else states[0]
        if isinstance(state, Exception):
            raise state
        return [_make_port(d, value) for d, value in state.items()]

    class FakeSerial:
        def __init__(self, port, baudrate):
            opened.append((port, baudrate))

        def close(self):
            pass

    monkeypatch.setattr(avr_tool.serial.tools.list_ports, "comports", comports)
    monkeypatch.setattr(avr_tool.serial, "Serial", FakeSerial)
    monkeypatch.setattr(avr_tool, "_PORT_POLL_S", 0)
    monkeypatch.setattr(avr_tool, "_BOOTLOADER_PORT_WAIT_S", 0.05)
    monkeypatch.setattr(avr_tool, "_BOOTLOADER_LEAVE_WAIT_S", 0.05)
    monkeypatch.setattr(avr_tool, "_PORT_RETURN_WAIT_S", 0.05)
    monkeypatch.setattr(avr_tool, "_PORT_ACCESS_WAIT_S", 0)
    monkeypatch.setattr(avr_tool.os.path, "exists", lambda p: True)
    return states, opened


def _fake_popen(monkeypatch, states=None, after=None):
    """Record avrdude commands. `after`: the port states once avrdude ends."""
    commands = []

    class FakePopen:
        returncode = 0

        def __init__(self, cmd, **kw):
            commands.append(cmd)

        def communicate(self, timeout=None):
            if after is not None:
                states[:] = after
            return b"", b"avrdude done"

    monkeypatch.setattr(avr_tool, "Popen", FakePopen)
    return commands


class TestTriggerReset:
    def test_follows_the_bootloader_to_a_new_port(self, bus):
        states, opened = bus
        states += [{"COM3": LEO}, {"COM3": LEO}, {}, {"COM4": LEO}]
        avrdude = _bare("COM3")
        assert avrdude._trigger_reset() is True
        assert opened == [("COM3", 1200)]
        assert avrdude.port == "COM4"

    def test_same_name_after_the_port_went_away(self, bus):
        states, _ = bus
        states += [{"/dev/ttyACM0": LEO}, {}, {"/dev/ttyACM0": LEO}]
        avrdude = _bare()
        assert avrdude._trigger_reset() is True
        assert avrdude.port == "/dev/ttyACM0"

    def test_no_change_keeps_the_port(self, bus):
        states, _ = bus
        states += [{"/dev/ttyACM0": LEO}]
        avrdude = _bare()
        assert avrdude._trigger_reset() is True
        assert avrdude.port == "/dev/ttyACM0"

    def test_another_board_is_never_taken(self, bus):
        """A board at another USB location that shows up during the reset is
        not the bootloader."""
        states, _ = bus
        states += [
            {"/dev/ttyACM2": LEO},
            {"/dev/ttyACM2": LEO, "/dev/ttyACM0": UNO},
        ]
        avrdude = _bare("/dev/ttyACM2")
        assert avrdude._trigger_reset() is True
        assert avrdude.port == "/dev/ttyACM2"

    def test_a_failed_listing_does_not_make_every_port_new(self, bus):
        """pyserial can raise while the Leonardo re-enumerates. The failure
        must not read as "no ports", or the next listing would make the Uno
        look like the new bootloader port."""
        states, _ = bus
        states += [
            {"/dev/ttyACM0": UNO, "/dev/ttyACM2": LEO},
            TypeError("int() can't convert non-string"),
            {"/dev/ttyACM0": UNO},
            {"/dev/ttyACM0": UNO, "/dev/ttyACM3": LEO},
        ]
        avrdude = _bare("/dev/ttyACM2")
        assert avrdude._trigger_reset() is True
        assert avrdude.port == "/dev/ttyACM3"

    def test_unknown_location_takes_any_new_port(self, bus):
        """Where the OS gives no USB location, the follow takes any new port."""
        states, _ = bus
        states += [{"COM3": None}, {"COM3": None, "COM4": None}]
        avrdude = _bare("COM3")
        assert avrdude._trigger_reset() is True
        assert avrdude.port == "COM4"

    def test_unrelated_new_port_is_ignored(self, bus):
        """Without a USB location, a new port with another known USB identity
        (here a CH340 bridge) is not the bootloader."""
        states, _ = bus
        states += [
            {"COM3": sketch(None)},
            {"COM3": sketch(None), "COM8": bridge(None)},
            {"COM3": sketch(None), "COM8": bridge(None), "COM4": boot(None)},
        ]
        avrdude = _bare("COM3")
        assert avrdude._trigger_reset() is True
        assert avrdude.port == "COM4"

    def test_other_leonardo_sketch_is_not_taken_without_location(self, bus):
        states, _ = bus
        states += [
            {"COM3": sketch(None)},
            {"COM3": sketch(None), "COM5": sketch(None)},
        ]
        avrdude = _bare("COM3")
        assert avrdude._trigger_reset() is True
        assert avrdude.port == "COM3"

    def test_port_already_in_the_bootloader_gets_no_reset(self, bus):
        states, opened = bus
        states += [{"COM4": boot(LEO)}]
        avrdude = _bare("COM4")
        assert avrdude._trigger_reset() is True
        assert opened == []
        assert avrdude.port == "COM4"

    def test_open_failure(self, bus, monkeypatch):
        states, _ = bus
        states += [{}]

        def refuse(port, baudrate):
            raise OSError("busy")

        monkeypatch.setattr(avr_tool.serial, "Serial", refuse)
        assert _bare()._trigger_reset() is False


class TestExecuteCommand:
    def test_flash_uses_the_followed_port(self, bus, monkeypatch):
        states, _ = bus
        states += [{"COM3": LEO}, {"COM3": LEO}, {"COM3": LEO, "COM4": LEO}]
        commands = _fake_popen(monkeypatch)
        avrdude = _bare("COM3")
        avrdude.flash_firmware("fw.hex")
        (cmd,) = commands
        assert cmd[cmd.index("-P") + 1] == "COM4"

    def test_other_boards_bootloader_first_selected_one_later(self, bus, monkeypatch):
        """Two Leonardos: the other board's bootloader comes up first."""
        states, _ = bus
        states += [
            {"COM3": sketch(LEO), "COM5": sketch(OTHER)},
            {"COM6": boot(OTHER)},
            {"COM6": boot(OTHER), "COM4": boot(LEO)},
        ]
        commands = _fake_popen(monkeypatch)
        _bare("COM3").flash_firmware("fw.hex")
        (cmd,) = commands
        assert cmd[cmd.index("-P") + 1] == "COM4"

    def test_port_already_in_the_bootloader_is_used_directly(self, bus, monkeypatch):
        states, opened = bus
        states += [{"COM4": boot(LEO)}]
        commands = _fake_popen(monkeypatch)
        _bare("COM4").flash_firmware("fw.hex")
        assert opened == []
        (cmd,) = commands
        assert cmd[cmd.index("-P") + 1] == "COM4"

    def test_port_is_where_the_sketch_came_back(self, bus, monkeypatch):
        """A Leonardo on ttyACM2 can come back on ttyACM3 after a probe, so
        the flash must go to the port the sketch came back on."""
        states, _ = bus
        states += [{"/dev/ttyACM2": LEO}, {}, {"/dev/ttyACM2": LEO}]
        _fake_popen(
            monkeypatch,
            states,
            after=[{"/dev/ttyACM2": LEO}, {}, {"/dev/ttyACM3": LEO}],
        )
        avrdude = _bare("/dev/ttyACM2")
        avrdude.test_connection(["-v", "-F"])
        assert avrdude.port == "/dev/ttyACM3"

    def test_sketch_that_does_not_come_back_keeps_the_port(self, bus, monkeypatch):
        states, _ = bus
        states += [{"/dev/ttyACM2": LEO}, {}, {"/dev/ttyACM2": LEO}]
        _fake_popen(monkeypatch, states, after=[{}])
        avrdude = _bare("/dev/ttyACM2")
        avrdude.test_connection(["-v", "-F"])
        assert avrdude.port == "/dev/ttyACM2"

    def test_no_reset_for_a_328p(self, bus, monkeypatch):
        states, opened = bus
        states += [{"/dev/ttyACM0": UNO}]
        commands = _fake_popen(monkeypatch)
        avrdude = _bare("/dev/ttyACM0", partno="atmega328p")
        avrdude.test_connection(["-v", "-F"])
        assert opened == [] and len(commands) == 1
        assert avrdude.port == "/dev/ttyACM0"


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
