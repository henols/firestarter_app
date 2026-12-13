"""MCU-signature detection for a blind firmware install (issue #165)."""

from unittest.mock import MagicMock

import pytest

from firestarter import firmware
from firestarter.constants import FLAG_FORCE
from firestarter.firmware import FirmwareManager, detect_avr_board, parse_signature

PORT = "/dev/ttyACM1"


def _out(sig):
    return f"avrdude: Device signature = 0x{sig}\navrdude done.  Thank you."


class TestParseSignature:
    def test_modern_and_legacy_output(self):
        assert (
            parse_signature("avrdude: Device signature = 0x1e950f (probably m328p)")
            == "1e950f"
        )
        assert parse_signature("avrdude: Device signature = 0x1E9516") == "1e9516"

    def test_forced_mismatch_warning_still_parses(self):
        text = (
            "avrdude warning: expected signature for ATmega328P is 1E 95 0F\n"
            + _out("1e9516")
        )
        assert parse_signature(text) == "1e9516"

    def test_avrdude_8_output(self):
        text = "avrdude: Device signature = 1E 95 0F (ATmega328P, ATA6614Q, LGT8F328P)"
        assert parse_signature(text) == "1e950f"

    def test_last_retry_line_is_the_result(self):
        text = (
            "Device signature = 00 00 00 (retrying)\n"
            "Device signature = 1E 95 87 (ATmega32U4)\n"
        )
        assert parse_signature(text) == "1e9587"

    @pytest.mark.parametrize(
        "text",
        [
            "Device signature = 00 00 00 (retrying)\nDevice signature = 00 00 00\n",
            "Device signature = 0x000000",
            "Device signature = FF FF FF",
        ],
    )
    def test_no_answer_is_not_a_signature(self, text):
        assert parse_signature(text) is None

    @pytest.mark.parametrize(
        "text",
        ["", None, "garbage", "Device signature = 0x12", "Device signature = 1E 95"],
    )
    def test_garbage(self, text):
        assert parse_signature(text) is None


def _fake_avrdude(monkeypatch, answers):
    """answers: partno -> output text, or an Exception to raise."""
    probed = []

    class Fake:
        def __init__(self, partno, **kw):
            self.partno = partno
            self.port = kw["port"]
            probed.append((partno, kw["programmer_id"], kw["baud_rate"]))

        def test_connection(self, extra_flags=None, timeout=30):
            # avrdude 8 prints the signature only with -v.
            assert extra_flags == ["-v", "-F"]
            ans = answers.get(self.partno, "")
            if isinstance(ans, Exception):
                raise ans
            return ans, 1

    monkeypatch.setattr(firmware, "Avrdude", Fake)
    return probed


class TestDetectAvrBoard:
    @pytest.mark.parametrize(
        ("partno", "sig", "board"),
        [
            ("atmega328pb", "1e9516", "uno328pb"),
            ("atmega328p", "1e950f", "uno"),
            ("atmega32u4", "1e9587", "leonardo"),
        ],
    )
    def test_maps_signature(self, monkeypatch, partno, sig, board):
        _fake_avrdude(monkeypatch, {partno: _out(sig)})
        assert detect_avr_board(PORT) == (board, sig, PORT)

    def test_stops_at_first_hit_and_probes_328pb_first(self, monkeypatch):
        probed = _fake_avrdude(monkeypatch, {"atmega328pb": _out("1e9516")})
        detect_avr_board(PORT)
        assert probed == [("atmega328pb", "urclock", 115200)]

    def test_leonardo_probed_last(self, monkeypatch):
        probed = _fake_avrdude(monkeypatch, {"atmega32u4": _out("1e9587")})
        detect_avr_board(PORT)
        assert [p[0] for p in probed] == ["atmega328pb", "atmega328p", "atmega32u4"]

    def test_failures_are_swallowed(self, monkeypatch):
        _fake_avrdude(monkeypatch, {"atmega328pb": RuntimeError("boom")})
        assert detect_avr_board(PORT) is None

    def test_no_answer_tries_the_next_probe(self, monkeypatch):
        no_answer = "avrdude: Device signature = 00 00 00\nError: invalid signature"
        probed = _fake_avrdude(
            monkeypatch,
            {"atmega328p": no_answer, "atmega328pb": "Device signature = 1E 95 16"},
        )
        assert detect_avr_board(PORT, kind="uno") == ("uno328pb", "1e9516", PORT)
        assert [p[0] for p in probed] == ["atmega328p", "atmega328pb"]

    def test_returns_the_port_the_board_came_back_on(self, monkeypatch):
        """A Leonardo sketch can come back on another port after the probe."""

        class Moving:
            def __init__(self, partno, **kw):
                self.port = kw["port"]

            def test_connection(self, extra_flags=None, timeout=30):
                self.port = "/dev/ttyACM3"
                return "Device signature = 1E 95 87 (ATmega32U4)", 0

        monkeypatch.setattr(firmware, "Avrdude", Moving)
        assert detect_avr_board(PORT, kind="leonardo") == (
            "leonardo",
            "1e9587",
            "/dev/ttyACM3",
        )

    def test_unknown_signature_is_none(self, monkeypatch):
        _fake_avrdude(monkeypatch, {"atmega328pb": _out("1e9999")})
        assert detect_avr_board(PORT) is None


def _manager(monkeypatch, detected):
    monkeypatch.setattr("firestarter.__version__", "3.3.0b20")
    fm = FirmwareManager(config_manager=MagicMock())
    monkeypatch.setattr(fm, "check_current_firmware", lambda **_kw: (None, None, None))
    monkeypatch.setattr(
        fm,
        "fetch_release_info",
        lambda channel="stable", version=None, board="uno", **_kw: (
            "3.3.0b19",
            f"https://example.invalid/{board}.hex",
        ),
    )
    monkeypatch.setattr(fm, "_download_firmware_file", lambda url: "/tmp/x.hex")
    installed = {}
    monkeypatch.setattr(
        fm, "_install_firmware", lambda **kw: installed.update(kw) or True
    )
    calls = []

    def fake_detect(port, *a, **k):
        calls.append(port)
        if detected is None or len(detected) == 3:
            return detected
        return (*detected, port)

    monkeypatch.setattr(firmware, "detect_avr_board", fake_detect)
    return fm, installed, calls


class TestBlindInstallWiring:
    def test_auto_detects_board(self, monkeypatch):
        fm, installed, _ = _manager(monkeypatch, ("uno328pb", "1e9516"))
        assert fm.manage_firmware_update(install_flag=True, port_override=PORT)
        assert installed["board"] == "uno328pb"

    def test_detected_board_has_no_unverified_warning(self, monkeypatch, caplog):
        fm, installed, _ = _manager(monkeypatch, ("leonardo", "1e9587"))
        with caplog.at_level("WARNING"):
            assert fm.manage_firmware_update(install_flag=True, port_override=PORT)
        assert installed["board"] == "leonardo"
        assert "not verified" not in caplog.text

    def test_explicit_board_without_signature_warns(self, monkeypatch, caplog):
        fm, installed, _ = _manager(monkeypatch, None)
        with caplog.at_level("WARNING"):
            assert fm.manage_firmware_update(
                install_flag=True,
                port_override=PORT,
                board_override="uno",
                board_explicit=True,
            )
        assert installed["board"] == "uno"
        assert "not verified" in caplog.text

    def test_flashes_the_port_the_probe_left_the_board_on(self, monkeypatch):
        fm, installed, _ = _manager(monkeypatch, ("leonardo", "1e9587", "/dev/ttyACM3"))
        assert fm.manage_firmware_update(install_flag=True, port_override=PORT)
        assert installed["board"] == "leonardo"
        assert installed["target_port"] == "/dev/ttyACM3"

    def test_no_signature_keeps_old_refusal(self, monkeypatch, caplog):
        fm, installed, _ = _manager(monkeypatch, None)
        with caplog.at_level("ERROR"):
            ok = fm.manage_firmware_update(install_flag=True, port_override=PORT)
        assert ok is False and not installed
        assert "cannot be chosen automatically" in caplog.text

    def test_mismatch_refused(self, monkeypatch, caplog):
        fm, installed, _ = _manager(monkeypatch, ("uno328pb", "1e9516"))
        with caplog.at_level("ERROR"):
            ok = fm.manage_firmware_update(
                install_flag=True,
                port_override=PORT,
                board_override="uno",
                board_explicit=True,
            )
        assert ok is False and not installed
        assert "uno328pb" in caplog.text and "uno" in caplog.text

    def test_mismatch_with_force_proceeds(self, monkeypatch):
        fm, installed, _ = _manager(monkeypatch, ("uno328pb", "1e9516"))
        ok = fm.manage_firmware_update(
            install_flag=True,
            port_override=PORT,
            board_override="uno",
            board_explicit=True,
            flags=FLAG_FORCE,
        )
        assert ok is True and installed["board"] == "uno"

    def test_explicit_match_unchanged(self, monkeypatch):
        fm, installed, _ = _manager(monkeypatch, ("leonardo", "1e9587"))
        assert fm.manage_firmware_update(
            install_flag=True,
            port_override=PORT,
            board_override="leonardo",
            board_explicit=True,
        )
        assert installed["board"] == "leonardo"

    def test_usb_hid_board_never_probes(self, monkeypatch):
        fm, _, calls = _manager(monkeypatch, ("uno", "1e950f"))
        monkeypatch.setattr("firestarter.channel.is_prerelease_build", lambda: True)
        monkeypatch.setattr(
            firmware.FirmwareManager,
            "_hid_isp_loader_ready",
            staticmethod(lambda touch=False: False),
        )
        fm.manage_firmware_update(
            install_flag=True, board_override="micropetal", board_explicit=True
        )
        assert calls == []

    def test_identified_firmware_never_probes(self, monkeypatch):
        fm, _, calls = _manager(monkeypatch, ("uno", "1e950f"))
        monkeypatch.setattr(
            fm, "check_current_firmware", lambda **_kw: (PORT, "3.3.0b1", "uno")
        )
        fm.manage_firmware_update(install_flag=True)
        assert calls == []

    def test_no_install_requested_never_probes(self, monkeypatch):
        fm, _, calls = _manager(monkeypatch, ("uno", "1e950f"))
        fm.manage_firmware_update(port_override=PORT)
        assert calls == []


class TestProbePlanFromUsbIdentity:
    """The USB identity of the port picks the probes; the signature decides."""

    @pytest.mark.parametrize(
        ("kind", "order"),
        [
            ("uno", ["atmega328p", "atmega328pb"]),
            ("leonardo", ["atmega32u4"]),
            ("serial-bridge", ["atmega328pb", "atmega328p"]),
            (None, ["atmega328pb", "atmega328p", "atmega32u4"]),
        ],
    )
    def test_probe_order(self, monkeypatch, kind, order):
        probed = _fake_avrdude(monkeypatch, {})
        assert detect_avr_board(PORT, kind=kind) is None
        assert [p[0] for p in probed] == order

    def test_firestarter_port_is_never_probed(self, monkeypatch):
        """The 1200-baud reset of a 32U4 probe restarts a MicroPetal with the
        ROM touch in its ROM loader."""
        probed = _fake_avrdude(monkeypatch, {})
        assert detect_avr_board(PORT, kind="firestarter") is None
        assert probed == []

    def test_signature_still_decides(self, monkeypatch):
        """A 328PB on a genuine-Uno USB identity is still a 328PB."""
        _fake_avrdude(monkeypatch, {"atmega328pb": _out("1e9516")})
        assert detect_avr_board(PORT, kind="uno") == ("uno328pb", "1e9516", PORT)
