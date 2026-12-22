"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Host firmware-version refuse-guard acceptance suite.

Covers these paths through SerialCommunicator._probe_port's too-old firmware guard:

  1. v2.x firmware -> raises FirmwareOutdatedError with the fixed message.
  2. v3.0.0 firmware -> no raise.
  3. FIRESTARTER_DEV_ALLOW_PRE_V12=1 -> bypass even on v2.x firmware
     (developer-only escape hatch for bench scripts).
  4. Malformed version string -> major defaults to 0 -> refuse fires.
  5. No identity in the ack -> refuse fires.

The version rides in the MSG_OK_READY ack and is decoded into
`SerialCommunicator.firmware_identity`. These tests feed a real ack that
carries the version. _validate_firmware_version receives the
"<major>.<minor>.<patch>" shape, because _probe_port strips the ":<board>"
suffix with a [\\d.x]+ extraction.

The probe opens a fake port that answers the setup command with that ack.
"""

import contextlib
from unittest.mock import MagicMock

import pytest

from firestarter.serial_comm import FirmwareOutdatedError, SerialCommunicator

from .conftest import AnsweringSerial, port_opens
from .fixtures.ready_ack import ready_ack_frame


@contextlib.contextmanager
def _probe_with_identity(identity):
    """Open a fake port whose setup ack carries the identity string.

    `identity` mirrors the real wire value: "<version>:<board>", e.g.
    "3.0.0:uno". With the board suffix, _probe_port must strip it before the
    version policy runs. None sends the 2-byte ack that carries no identity.
    """
    with port_opens(AnsweringSerial(ready_ack_frame(identity=identity))):
        yield


def _probe():
    """Run _probe_port with a plain non-gated command (no bus-config)."""
    return SerialCommunicator._probe_port(
        port_name="/dev/null",
        baud_rate=250000,
        command_to_send={"state": 1},
        config_manager=MagicMock(),
    )


class TestFirmwareVersionGuard:
    """The host refuses firmware below major version 3 at probe time."""

    def test_refuse_pre_v3_firmware(self):
        """Refuse: v2.0.11 firmware must trip the guard."""
        with _probe_with_identity("2.0.11:uno"):
            with pytest.raises(
                FirmwareOutdatedError, match="too old for this CLI"
            ) as exc_info:
                _probe()
            # Wording assertions: the exception must name the version it
            # saw and the concrete remedy command.
            assert "2.0.11" in str(exc_info.value)
            assert "firestarter fw --install" in str(exc_info.value)
            assert "3.0.0 or later" in str(exc_info.value)

    def test_accept_v3_firmware(self):
        """Accept: v3.0.0 firmware passes the guard."""
        with _probe_with_identity("3.0.0:uno"):
            try:
                _probe()
            except FirmwareOutdatedError as exc:
                pytest.fail(f"v3.0.0 firmware should NOT trip the guard; got: {exc}")

    def test_dev_escape_hatch_env_var(self, monkeypatch):
        """Escape hatch: FIRESTARTER_DEV_ALLOW_PRE_V12=1 bypasses."""
        monkeypatch.setenv("FIRESTARTER_DEV_ALLOW_PRE_V12", "1")
        with _probe_with_identity("2.0.11:uno"):
            try:
                _probe()
            except FirmwareOutdatedError as exc:
                pytest.fail(
                    f"Escape hatch should bypass the major-version refuse; got: {exc}"
                )

    def test_malformed_version_defaults_to_refuse(self):
        """Malformed: garbage version -> major=0 -> refuse."""
        # `x.x.x` matches the version-extraction pattern `[\d.x]+` (which accepts
        # 'x' literally) but cannot parse as int, so _validate_firmware_version
        # falls to major=0 and the too-old refusal fires.
        with _probe_with_identity("x.x.x:uno"):
            with pytest.raises(FirmwareOutdatedError, match="too old for this CLI"):
                _probe()

    def test_absent_identity_refuses(self):
        """Firmware that sends no identity in the ack must be refused.

        Such firmware emits the 2-byte MSG_OK_READY, leaving firmware_identity
        None. The host must NOT treat "no version reported" as "version fine".
        """
        with _probe_with_identity(None):
            with pytest.raises(FirmwareOutdatedError, match="did not report"):
                _probe()
