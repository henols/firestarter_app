"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Unit tests for the PY32F071 USB DFU firmware-install path.

No hardware and no pyusb are required: `find_dfu_interfaces` is monkeypatched to
hand back a fake device that records every control transfer, so the DFU wire
sequence itself is what these tests assert. That matters more than usual here —
no PY32F071 board exists yet, so this suite is currently the *only* check that
the sequence is well-formed.
"""

import types
from unittest.mock import MagicMock

import pytest

from firestarter import channel, firmware, py32_dfu
from firestarter.exceptions import FirmwareOperationError
from firestarter.firmware import FirmwareManager
from firestarter.py32_dfu import (
    DFU_DNLOAD,
    DFU_GETSTATUS,
    DFU_UPLOAD,
    DFUSE_ERASE_PAGE,
    DFUSE_SET_ADDRESS,
    DFUSE_VERSION,
    FLASH_BASE,
    STATE_DFU_IDLE,
    DfuInterface,
    DfuProtocolError,
    ImageError,
    Py32DfuFlasher,
    SectorRange,
    VerifyResult,
    erase_addresses,
    load_image,
    parse_dfuse_layout,
    parse_intel_hex,
)

# Fake USB device


class _FakeUsbDevice:
    """Records ctrl_transfer calls; answers DFU_GETSTATUS with a canned state.

    HOST-03 / C-6 (127-08): extended, not replaced, so HOST-03's tests exercise
    the same device model as the other 58. Two additions: a settable backing
    image served on DFU_UPLOAD, and a ``ctrl_transfer`` signature aligned to
    real pyusb 1.3.1 (5th param renamed ``data_or_wLength``, trailing
    ``timeout`` added). All production call-sites in ``py32_dfu.py`` pass
    every argument positionally, which is why the pre-alignment drift never
    surfaced as a test failure -- ``tests/test_pyusb_api_surface.py`` runs the
    download sequence with every call bound to the installed pyusb.
    """

    def __init__(
        self,
        status=0,
        state=STATE_DFU_IDLE,
        poll_ms=0,
        upload_image=b"",
        upload_block_size=64,
    ):
        self.calls = []
        self.status = status
        self.state = state
        self.poll_ms = poll_ms
        self.upload_image = upload_image
        self.upload_block_size = upload_block_size

    def ctrl_transfer(
        self,
        bmRequestType,  # noqa: N803
        bRequest,  # noqa: N803
        wValue=0,  # noqa: N803
        wIndex=0,  # noqa: N803
        data_or_wLength=None,  # noqa: N803
        timeout=None,
    ):
        self.calls.append((bmRequestType, bRequest, wValue, wIndex, data_or_wLength))
        if bRequest == DFU_GETSTATUS:
            poll = self.poll_ms
            return bytes(
                [
                    self.status,
                    poll & 0xFF,
                    (poll >> 8) & 0xFF,
                    (poll >> 16) & 0xFF,
                    self.state,
                    0,
                ]
            )
        if bRequest == DFU_UPLOAD:
            # DfuSe numbers data blocks from 2 (0 and 1 are reserved for
            # commands). Written here as an independent local constant --
            # not py32_dfu._DFUSE_FIRST_BLOCK -- so this fake models the
            # DfuSe convention on its own rather than importing the module
            # under test's private implementation detail.
            first_upload_block = 2
            offset = (wValue - first_upload_block) * self.upload_block_size
            if offset < 0:
                return b""
            requested = data_or_wLength if isinstance(data_or_wLength, int) else 0
            return bytes(self.upload_image[offset : offset + requested])
        return len(data_or_wLength) if data_or_wLength else 0

    # -- assertions helpers ------------------------------------------------

    def dnloads(self):
        """Every DFU_DNLOAD as ``(wBlockNum, payload_bytes)``."""
        return [
            (value, bytes(data) if data else b"")
            for _, request, value, _, data in self.calls
            if request == DFU_DNLOAD
        ]

    def uploads(self):
        """Every DFU_UPLOAD call as ``(wBlockNum, requested_length)``."""
        return [
            (value, data_or_wlength)
            for _, request, value, _, data_or_wlength in self.calls
            if request == DFU_UPLOAD
        ]

    def dfuse_commands(self):
        """Every wBlockNum==0 DNLOAD as ``(command, address_or_None)``."""
        out = []
        for block, payload in self.dnloads():
            if block != 0 or not payload:
                continue
            address = (
                int.from_bytes(payload[1:5], "little") if len(payload) >= 5 else None
            )
            out.append((payload[0], address))
        return out

    def data_blocks(self):
        """Every non-command DNLOAD carrying payload."""
        return [(b, p) for b, p in self.dnloads() if b != 0 and p]


def _interface(
    device, name="@Internal Flash /0x08000000/64*002Kg", dfuse=True, attributes=0
):
    return DfuInterface(
        device=device,
        vendor_id=0x1A86,
        product_id=0x8012,
        configuration=1,
        interface=0,
        alt_setting=0,
        protocol=py32_dfu.DFU_PROTOCOL_DFU_MODE,
        name=name if dfuse else "PY32 bootloader",
        transfer_size=64,
        dfu_version=DFUSE_VERSION if dfuse else 0x0110,
        attributes=attributes,
    )


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    """Poll loops must not actually sleep in tests."""
    monkeypatch.setattr(py32_dfu, "_sleep", lambda _seconds: None)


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
        target = tmp_path / "firestarter_py32f071.bin"
        target.write_bytes(b"\x01\x02\x03\x04")
        base, payload = load_image(str(target))
        assert base == FLASH_BASE
        assert payload == b"\x01\x02\x03\x04"

    def test_empty_binary_is_rejected(self, tmp_path):
        target = tmp_path / "empty.bin"
        target.write_bytes(b"")
        with pytest.raises(ImageError, match="empty"):
            load_image(str(target))


# DfuSe memory layout


class TestDfuseLayout:
    def test_parses_st_style_mapping_string(self):
        layout = parse_dfuse_layout("@Internal Flash /0x08000000/64*002Kg")
        assert layout == [SectorRange(address=0x08000000, count=64, size=2048)]

    def test_parses_multiple_sector_runs_in_sequence(self):
        layout = parse_dfuse_layout("@Flash /0x08000000/4*001Ka,60*002Kg")
        assert layout[0] == SectorRange(0x08000000, 4, 1024)
        # Second run starts where the first ends — not at the declared base.
        assert layout[1] == SectorRange(0x08000000 + 4 * 1024, 60, 2048)

    def test_non_mapping_name_yields_no_layout(self):
        assert parse_dfuse_layout("PY32 bootloader") == []
        assert parse_dfuse_layout(None) == []


class TestEraseAddresses:
    def test_covers_only_sectors_the_image_touches(self):
        layout = [SectorRange(FLASH_BASE, 64, 2048)]
        addresses = erase_addresses(layout, FLASH_BASE, 3000, 2048)
        assert addresses == [FLASH_BASE, FLASH_BASE + 2048]

    def test_falls_back_to_uniform_grid_without_layout(self):
        addresses = erase_addresses([], FLASH_BASE, 5000, 2048)
        assert addresses == [FLASH_BASE, FLASH_BASE + 2048, FLASH_BASE + 4096]

    def test_image_outside_published_layout_is_refused(self):
        layout = [SectorRange(FLASH_BASE, 1, 2048)]
        with pytest.raises(ImageError, match="outside the device"):
            erase_addresses(layout, 0x08010000, 512, 2048)

    def test_zero_length_erases_nothing(self):
        assert (
            erase_addresses([SectorRange(FLASH_BASE, 4, 2048)], FLASH_BASE, 0, 2048)
            == []
        )


# The DFU download sequence


class TestDfuseDownload:
    def _flash(self, monkeypatch, tmp_path, payload, name=None, dfuse=True):
        device = _FakeUsbDevice()
        kwargs = {"dfuse": dfuse}
        if name is not None:
            kwargs["name"] = name
        interface = _interface(device, **kwargs)
        monkeypatch.setattr(
            py32_dfu, "find_dfu_interfaces", lambda vid=None, pid=None: [interface]
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(payload)
        assert Py32DfuFlasher().flash(str(image)) is True
        return device

    def test_erases_then_sets_address_then_writes_blocks_from_two(
        self, monkeypatch, tmp_path
    ):
        # 130 bytes with a 64-byte transfer size => 3 blocks, 1 sector.
        device = self._flash(monkeypatch, tmp_path, bytes(range(130)))

        commands = device.dfuse_commands()
        assert (DFUSE_ERASE_PAGE, FLASH_BASE) in commands
        # Address pointer is set after erase and before the first data block.
        assert (DFUSE_SET_ADDRESS, FLASH_BASE) in commands

        blocks = device.data_blocks()
        assert [block for block, _ in blocks] == [2, 3, 4]
        assert b"".join(payload for _, payload in blocks) == bytes(range(130))
        assert len(blocks[0][1]) == 64  # honours wTransferSize
        assert len(blocks[-1][1]) == 2  # short final block

    def test_finishes_with_a_zero_length_download(self, monkeypatch, tmp_path):
        device = self._flash(monkeypatch, tmp_path, bytes(64))
        # Last DNLOAD carries no payload — the DFU end-of-transfer signal.
        last_block, last_payload = device.dnloads()[-1]
        assert last_payload == b""
        assert last_block == 3  # one data block was 2, so the terminator is 3

    def test_erase_count_follows_image_size(self, monkeypatch, tmp_path):
        device = self._flash(monkeypatch, tmp_path, bytes(5000))
        erases = [
            addr for cmd, addr in device.dfuse_commands() if cmd == DFUSE_ERASE_PAGE
        ]
        assert erases == [FLASH_BASE, FLASH_BASE + 2048, FLASH_BASE + 4096]

    def test_plain_dfu11_device_skips_erase_and_numbers_from_zero(
        self, monkeypatch, tmp_path
    ):
        image = bytes(range(100))
        device = self._flash(monkeypatch, tmp_path, image, dfuse=False)
        # Plain DFU 1.1 numbers data blocks from 0 (so block 0 carries payload,
        # not a DfuSe command) and the run ends with a zero-length terminator.
        assert device.dnloads() == [
            (0, image[:64]),
            (1, image[64:]),
            (2, b""),
        ]

    def test_device_without_layout_uses_fallback_page_grid(self, monkeypatch, tmp_path):
        device = self._flash(
            monkeypatch, tmp_path, bytes(100), name="PY32 bootloader", dfuse=True
        )
        erases = [
            addr for cmd, addr in device.dfuse_commands() if cmd == DFUSE_ERASE_PAGE
        ]
        assert erases == [FLASH_BASE]


class TestDownloadFailures:
    def test_error_status_from_device_raises(self, monkeypatch, tmp_path):
        device = _FakeUsbDevice(status=0x0F, state=py32_dfu.STATE_ERROR)
        monkeypatch.setattr(
            py32_dfu,
            "find_dfu_interfaces",
            lambda vid=None, pid=None: [_interface(device)],
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(bytes(64))
        with pytest.raises(DfuProtocolError):
            Py32DfuFlasher().flash(str(image))

    def test_missing_device_raises_with_bootloader_instructions(
        self, monkeypatch, tmp_path
    ):
        monkeypatch.setattr(
            py32_dfu, "find_dfu_interfaces", lambda vid=None, pid=None: []
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(bytes(64))
        with pytest.raises(py32_dfu.DfuDeviceNotFoundError, match="BOOT0"):
            Py32DfuFlasher().flash(str(image))

    def test_image_larger_than_flash_is_refused(self, monkeypatch, tmp_path):
        monkeypatch.setattr(
            py32_dfu,
            "find_dfu_interfaces",
            lambda vid=None, pid=None: [_interface(_FakeUsbDevice())],
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(bytes(py32_dfu.FLASH_SIZE + 1))
        with pytest.raises(ImageError, match="outside"):
            Py32DfuFlasher().flash(str(image))

    def test_malformed_usb_id_is_rejected_early(self):
        with pytest.raises(py32_dfu.DfuError, match="VID:PID"):
            Py32DfuFlasher(usb_id="not-an-id")

    def test_usb_id_is_parsed_as_hex(self):
        flasher = Py32DfuFlasher(usb_id="1A86:8012")
        assert (flasher.vendor_id, flasher.product_id) == (0x1A86, 0x8012)


class TestUnrelatedDeviceSafety:
    """DFU *runtime* interfaces on unrelated peripherals must never be touched.

    Regression guard for a real finding: the dev container exposes a webcam
    (04f2:b751) advertising a DFU runtime interface. An earlier revision of
    select_interface() took interfaces[0] and would have sent it DFU_DETACH and
    then flashed Firestarter firmware into it.
    """

    def _runtime_interface(self, device, vid=0x04F2, pid=0xB751):
        interface = _interface(device)
        interface.protocol = py32_dfu.DFU_PROTOCOL_RUNTIME
        interface.vendor_id = vid
        interface.product_id = pid
        interface.name = None
        return interface

    def test_runtime_only_bus_is_refused_and_untouched(self, monkeypatch, tmp_path):
        device = _FakeUsbDevice()
        monkeypatch.setattr(
            py32_dfu,
            "find_dfu_interfaces",
            lambda vid=None, pid=None: [self._runtime_interface(device)],
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(bytes(64))
        with pytest.raises(py32_dfu.DfuDeviceNotFoundError, match="runtime"):
            Py32DfuFlasher().flash(str(image))
        # The load-bearing assertion: not one control transfer reached the device.
        assert device.calls == []

    def test_named_runtime_device_is_detached(self, monkeypatch, tmp_path):
        device = _FakeUsbDevice()
        runtime = self._runtime_interface(device)
        dfu_mode = _interface(device)
        scans = iter([[runtime], [dfu_mode]])
        monkeypatch.setattr(
            py32_dfu, "find_dfu_interfaces", lambda vid=None, pid=None: next(scans)
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(bytes(64))
        # Explicit --usb-id is the operator opting in; DETACH is then allowed.
        assert Py32DfuFlasher(usb_id="04f2:b751").flash(str(image)) is True
        assert any(
            request == py32_dfu.DFU_DETACH for _, request, _, _, _ in device.calls
        )

    def test_multiple_dfu_mode_devices_are_refused(self, monkeypatch, tmp_path):
        first = _FakeUsbDevice()
        second = _FakeUsbDevice()
        monkeypatch.setattr(
            py32_dfu,
            "find_dfu_interfaces",
            lambda vid=None, pid=None: [_interface(first), _interface(second)],
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(bytes(64))
        with pytest.raises(py32_dfu.DfuDeviceNotFoundError, match="--usb-id"):
            Py32DfuFlasher().flash(str(image))
        assert first.calls == [] and second.calls == []

    def test_hint_ignores_runtime_only_devices(self, monkeypatch):
        monkeypatch.setattr(
            py32_dfu,
            "find_dfu_interfaces",
            lambda vid=None, pid=None: [self._runtime_interface(_FakeUsbDevice())],
        )
        assert py32_dfu.dfu_device_present() is False

    def test_hint_fires_for_a_device_in_dfu_mode(self, monkeypatch):
        monkeypatch.setattr(
            py32_dfu,
            "find_dfu_interfaces",
            lambda vid=None, pid=None: [_interface(_FakeUsbDevice())],
        )
        assert py32_dfu.dfu_device_present() is True


class TestReadbackVerification:
    """HOST-03 / D-09..D-12: post-write DFU_UPLOAD readback, against the mock.

    ROADMAP "Phase 127" Criterion 4: *fails **soft** (no exception, a
    recorded soft-fail state) when a mock device reports `bitCanUpload = 0`*.

    **Mock-only ceiling.** Every test in this class runs against
    `_FakeUsbDevice`. No PY32F071 board exists, `DFU_UPLOAD`/`bitCanUpload`
    support on real silicon is unknown, and the DfuSe-vs-plain-DFU-1.1 fork
    exercised here is entirely untested against reality. Nothing in this
    class claims the readback sequence is correct on a real bootloader --
    only that it behaves as designed against a mock that answers exactly as
    told.
    """

    def _flash(self, monkeypatch, tmp_path, payload, device, dfuse=True, attributes=0):
        interface = _interface(device, dfuse=dfuse, attributes=attributes)
        monkeypatch.setattr(
            py32_dfu, "find_dfu_interfaces", lambda vid=None, pid=None: [interface]
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(payload)
        flasher = Py32DfuFlasher()
        ok = flasher.flash(str(image))
        return flasher, ok

    def test_bit_can_upload_unset_fails_soft(self, monkeypatch, tmp_path):
        """A DfuSe device that does not advertise bitCanUpload never even
        attempts a readback -- flash() still returns True, raises nothing,
        and records SKIPPED_NO_UPLOAD (ROADMAP Criterion 4)."""
        payload = bytes(range(200))  # spans several 64-byte transfer blocks
        device = _FakeUsbDevice()
        flasher, ok = self._flash(
            monkeypatch, tmp_path, payload, device, dfuse=True, attributes=0
        )
        assert ok is True
        assert flasher.verify_result is VerifyResult.SKIPPED_NO_UPLOAD
        assert "bitCanUpload = 0" in flasher.verify_reason
        assert device.uploads() == []

    def test_plain_dfu11_fails_soft_with_cause_named(self, monkeypatch, tmp_path):
        """attributes=0x02 so the skip is attributable to the dialect (D-09),
        not to bitCanUpload -- plain DFU 1.1 never lets the host choose the
        load address, so a readback could not be compared to anything."""
        payload = bytes(range(200))
        device = _FakeUsbDevice()
        flasher, ok = self._flash(
            monkeypatch, tmp_path, payload, device, dfuse=False, attributes=0x02
        )
        assert ok is True
        assert flasher.verify_result is VerifyResult.SKIPPED_PLAIN_DFU
        assert flasher.verify_reason == "load address not under host control"
        assert device.uploads() == []

    def test_matching_readback_verifies(self, monkeypatch, tmp_path):
        """The payload spans several 64-byte blocks; the total bytes
        requested across every DFU_UPLOAD call covers the whole payload --
        proving a full-payload compare, not a spot-check (D-12)."""
        payload = bytes(range(200))
        device = _FakeUsbDevice(upload_image=payload, upload_block_size=64)
        flasher, ok = self._flash(
            monkeypatch, tmp_path, payload, device, dfuse=True, attributes=0x02
        )
        assert ok is True
        assert flasher.verify_result is VerifyResult.VERIFIED
        assert flasher.verify_reason is None
        total_requested = sum(length for _, length in device.uploads())
        assert total_requested >= len(payload)

    def test_differing_readback_is_a_hard_failure(self, monkeypatch, tmp_path):
        payload = bytes(range(200))
        offset = 50
        backing = bytearray(payload)
        backing[offset] = (backing[offset] + 1) % 256
        device = _FakeUsbDevice(upload_image=bytes(backing), upload_block_size=64)
        interface = _interface(device, dfuse=True, attributes=0x02)
        monkeypatch.setattr(
            py32_dfu, "find_dfu_interfaces", lambda vid=None, pid=None: [interface]
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(payload)
        flasher = Py32DfuFlasher()
        with pytest.raises(DfuProtocolError) as exc_info:
            flasher.flash(str(image))
        message = str(exc_info.value)
        assert f"0x{offset:08X}" in message
        assert f"0x{payload[offset]:02X}" in message
        assert f"0x{backing[offset]:02X}" in message
        assert flasher.verify_result is VerifyResult.MISMATCH

    def test_truncated_readback_is_a_hard_failure_too(self, monkeypatch, tmp_path):
        payload = bytes(range(200))
        backing = payload[:150]
        device = _FakeUsbDevice(upload_image=backing, upload_block_size=64)
        interface = _interface(device, dfuse=True, attributes=0x02)
        monkeypatch.setattr(
            py32_dfu, "find_dfu_interfaces", lambda vid=None, pid=None: [interface]
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(payload)
        flasher = Py32DfuFlasher()
        with pytest.raises(DfuProtocolError) as exc_info:
            flasher.flash(str(image))
        message = str(exc_info.value)
        assert str(len(backing)) in message
        assert str(len(payload)) in message
        assert flasher.verify_result is VerifyResult.MISMATCH

    def test_ordering_last_upload_precedes_finish(self, monkeypatch, tmp_path):
        """D-12, asserted on the recorded sequence: _finish() leaves DFU mode
        and the device resets off the bus, so a readback after it would be
        reading from nothing. The last DFU_UPLOAD must be strictly before
        the zero-length DFU_DNLOAD _finish() sends."""
        payload = bytes(range(200))
        device = _FakeUsbDevice(upload_image=payload, upload_block_size=64)
        flasher, ok = self._flash(
            monkeypatch, tmp_path, payload, device, dfuse=True, attributes=0x02
        )
        assert ok is True

        upload_indices = [
            i for i, call in enumerate(device.calls) if call[1] == DFU_UPLOAD
        ]
        zero_length_dnload_indices = [
            i
            for i, call in enumerate(device.calls)
            if call[1] == DFU_DNLOAD and not call[4]
        ]
        assert upload_indices, "expected at least one DFU_UPLOAD call"
        assert zero_length_dnload_indices, (
            "expected _finish()'s terminating zero-length DFU_DNLOAD"
        )
        assert upload_indices[-1] < zero_length_dnload_indices[-1]

    def test_mismatch_never_manifests(self, monkeypatch, tmp_path):
        """On the MISMATCH path, device.calls contains no zero-length
        DFU_DNLOAD at all -- _finish() never ran, so the device was never
        told to manifest an image proven wrong (D-11)."""
        payload = bytes(range(200))
        backing = bytearray(payload)
        backing[10] ^= 0xFF
        device = _FakeUsbDevice(upload_image=bytes(backing), upload_block_size=64)
        interface = _interface(device, dfuse=True, attributes=0x02)
        monkeypatch.setattr(
            py32_dfu, "find_dfu_interfaces", lambda vid=None, pid=None: [interface]
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(payload)
        flasher = Py32DfuFlasher()
        with pytest.raises(DfuProtocolError):
            flasher.flash(str(image))
        zero_length_dnloads = [
            call for call in device.calls if call[1] == DFU_DNLOAD and not call[4]
        ]
        assert zero_length_dnloads == []

    def test_pre_existing_construction_still_skips_soft(self, monkeypatch, tmp_path):
        """The blast-radius property (D-10): a flash set up exactly the way
        the pre-existing 58 tests set one up -- _interface(_FakeUsbDevice())
        with no attributes= argument -- still returns True and records
        SKIPPED_NO_UPLOAD. This is why all 58 pre-existing tests keep
        passing unmodified, and why D-10 kept flash()'s bool contract."""
        device = _FakeUsbDevice()
        interface = _interface(device)
        monkeypatch.setattr(
            py32_dfu, "find_dfu_interfaces", lambda vid=None, pid=None: [interface]
        )
        image = tmp_path / "fw.bin"
        image.write_bytes(bytes(64))
        flasher = Py32DfuFlasher()
        assert flasher.flash(str(image)) is True
        assert flasher.verify_result is VerifyResult.SKIPPED_NO_UPLOAD


# Board → install-method routing in firmware.py


class TestBoardRouting:
    @pytest.mark.parametrize(
        ("board", "expected"),
        [
            ("uno", firmware.FLASH_METHOD_AVRDUDE),
            ("uno328pb", firmware.FLASH_METHOD_AVRDUDE),
            ("leonardo", firmware.FLASH_METHOD_AVRDUDE),
            ("LEONARDO", firmware.FLASH_METHOD_AVRDUDE),
            ("py32f071", firmware.FLASH_METHOD_DFU),
            ("micropetal_uno", firmware.FLASH_METHOD_HID_ISP),
            ("MICROPETAL_UNO", firmware.FLASH_METHOD_HID_ISP),
            ("PY32F071", firmware.FLASH_METHOD_DFU),
            ("some-future-avr", firmware.FLASH_METHOD_AVRDUDE),
            (None, firmware.FLASH_METHOD_AVRDUDE),
        ],
    )
    def test_flash_method_per_board(self, board, expected):
        assert firmware.flash_method(board) == expected

    def test_avr_asset_name_is_unchanged(self):
        assert firmware.asset_candidates("uno") == ["firestarter_uno.hex"]
        assert firmware._asset_label("uno") == "'firestarter_uno.hex'"

    def test_dfu_board_prefers_hex_and_accepts_bin(self):
        # .hex is what the firmware release publishes (same convention as the AVR
        # boards) and carries its own load address; .bin is the local-build escape
        # hatch.
        assert firmware.asset_candidates("py32f071") == [
            "firestarter_py32f071.hex",
            "firestarter_py32f071.bin",
        ]

    def test_asset_pick_prefers_hex_for_dfu_board(self):
        assets = [
            {"name": "firestarter_py32f071.bin", "browser_download_url": "bin-url"},
            {"name": "firestarter_py32f071.hex", "browser_download_url": "hex-url"},
        ]
        assert firmware._pick_asset(assets, "py32f071") == "hex-url"

    def test_asset_pick_falls_back_to_bin_for_dfu_board(self):
        assets = [
            {"name": "firestarter_py32f071.bin", "browser_download_url": "bin-url"}
        ]
        assert firmware._pick_asset(assets, "py32f071") == "bin-url"

    def test_asset_pick_ignores_other_boards(self):
        assets = [{"name": "firestarter_leonardo.hex", "browser_download_url": "u"}]
        assert firmware._pick_asset(assets, "uno") is None


class TestBetaChannelGate:
    """py32f071 install is beta-only: enabled off `beta`, disabled off `main`.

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

    def test_board_hidden_from_choices_on_stable(self, monkeypatch):
        monkeypatch.setattr(channel, "is_prerelease_build", lambda: False)
        assert channel.available_boards(
            ("uno", "uno328pb", "leonardo", "py32f071")
        ) == [
            "uno",
            "uno328pb",
            "leonardo",
        ]

    def test_board_present_in_choices_on_beta(self, monkeypatch):
        monkeypatch.setattr(channel, "is_prerelease_build", lambda: True)
        assert "py32f071" in channel.available_boards(
            ("uno", "uno328pb", "leonardo", "py32f071")
        )

    def test_avr_boards_are_never_gated(self, monkeypatch):
        monkeypatch.setattr(channel, "is_prerelease_build", lambda: False)
        for board in ("uno", "uno328pb", "leonardo"):
            assert channel.is_board_available(board) is True

    def test_dfu_install_refused_on_stable(self, monkeypatch):
        """The service layer refuses too — the gate is not CLI-only."""
        monkeypatch.setattr(firmware, "is_board_available", lambda board: False)
        fm = FirmwareManager(config_manager=MagicMock())
        with pytest.raises(FirmwareOperationError, match="pre-release builds only"):
            fm._install_with_dfu("/tmp/fw.hex", "py32f071")

    def test_dfu_probe_refused_on_stable(self, monkeypatch):
        monkeypatch.setattr(channel, "is_prerelease_build", lambda: False)
        fm = FirmwareManager(config_manager=MagicMock())
        with pytest.raises(FirmwareOperationError, match="pre-release builds only"):
            fm.probe_dfu()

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


class TestInstallWithDfuVerifyLogging:
    """HOST-03 / D-10, D-11: `_install_with_dfu`'s operator-facing wording.

    These three tests are the phase's **only** log-text assertions. D-10
    requires the verification *state* to be asserted as an enum --
    `TestReadbackVerification` above does exactly that -- while the
    operator-facing wording itself (the completion line must say *written
    but NOT verified*) is a named requirement that can only be checked as
    text. Asserting it here is consistent with D-10, not a violation of it.
    """

    def _manager(self, monkeypatch, device, dfuse=True, attributes=0):
        fm = FirmwareManager(config_manager=MagicMock())
        # Bypass the channel gate itself -- this class exercises verify-aware
        # logging, not TestBetaChannelGate's gate behaviour.
        monkeypatch.setattr(firmware, "is_board_available", lambda board: True)
        interface = _interface(device, dfuse=dfuse, attributes=attributes)
        monkeypatch.setattr(
            py32_dfu, "find_dfu_interfaces", lambda vid=None, pid=None: [interface]
        )
        return fm

    def test_unverified_install_warns_and_says_not_verified(
        self, monkeypatch, tmp_path, caplog
    ):
        device = _FakeUsbDevice()  # attributes=0 -> SKIPPED_NO_UPLOAD
        fm = self._manager(monkeypatch, device, dfuse=True, attributes=0)
        image = tmp_path / "fw.bin"
        image.write_bytes(bytes(64))
        with caplog.at_level("INFO"):
            ok = fm._install_with_dfu(str(image), "py32f071")
        assert ok is True
        warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
        assert any("bitCanUpload = 0" in m for m in warnings)
        all_messages = [r.getMessage() for r in caplog.records]
        assert any("written but NOT verified" in m for m in all_messages)

    def test_verified_install_reports_verification_not_the_warning(
        self, monkeypatch, tmp_path, caplog
    ):
        payload = bytes(range(200))
        device = _FakeUsbDevice(upload_image=payload, upload_block_size=64)
        fm = self._manager(monkeypatch, device, dfuse=True, attributes=0x02)
        image = tmp_path / "fw.bin"
        image.write_bytes(payload)
        with caplog.at_level("INFO"):
            ok = fm._install_with_dfu(str(image), "py32f071")
        assert ok is True
        all_messages = [r.getMessage() for r in caplog.records]
        assert not any("written but NOT verified" in m for m in all_messages)
        assert any("verified" in m for m in all_messages)

    def test_mismatch_raises_firmware_operation_error_naming_the_offset(
        self, monkeypatch, tmp_path
    ):
        payload = bytes(range(200))
        offset = 50
        backing = bytearray(payload)
        backing[offset] = (backing[offset] + 1) % 256
        device = _FakeUsbDevice(upload_image=bytes(backing), upload_block_size=64)
        fm = self._manager(monkeypatch, device, dfuse=True, attributes=0x02)
        image = tmp_path / "fw.bin"
        image.write_bytes(payload)
        with pytest.raises(FirmwareOperationError) as exc_info:
            fm._install_with_dfu(str(image), "py32f071")
        assert f"0x{offset:08X}" in str(exc_info.value)


class TestPortlessInstall:
    """A board in DFU mode exposes no serial port — the install must not need one."""

    @pytest.fixture(autouse=True)
    def _prerelease_cli(self, monkeypatch):
        """A pre-release CLI: a stable CLI refuses the pre-release tags below."""
        monkeypatch.setattr("firestarter.__version__", "3.3.0b20")

    def _manager(self, monkeypatch, board):
        fm = FirmwareManager(config_manager=MagicMock())
        # No identity read is possible: the bootloader speaks DFU, not CDC.
        monkeypatch.setattr(
            fm, "check_current_firmware", lambda *a, **kw: (None, None, None)
        )
        monkeypatch.setattr(
            fm, "fetch_release_info", lambda **kw: ("3.3.0b12", "http://x/fw.bin")
        )
        monkeypatch.setattr(fm, "_download_firmware_file", lambda url: "/tmp/fw.bin")
        recorded = {}

        def fake_dfu(image_path, board_name, usb_id=None):
            recorded["image_path"] = image_path
            recorded["board"] = board_name
            recorded["usb_id"] = usb_id
            return True

        monkeypatch.setattr(fm, "_install_with_dfu", fake_dfu)
        monkeypatch.setattr(firmware.os.path, "exists", lambda p: False)
        return fm, recorded

    def test_dfu_board_installs_without_a_serial_port(self, monkeypatch):
        fm, recorded = self._manager(monkeypatch, "py32f071")
        ok = fm.manage_firmware_update(
            install_flag=True, board_override="py32f071", usb_id="1a86:8012"
        )
        assert ok is True
        assert recorded["board"] == "py32f071"
        assert recorded["usb_id"] == "1a86:8012"

    def test_avr_board_still_requires_a_port(self, monkeypatch):
        fm, _ = self._manager(monkeypatch, "uno")
        assert (
            fm.manage_firmware_update(install_flag=True, board_override="uno") is False
        )

    def test_explicit_board_conflicting_with_attached_board_is_refused(
        self, monkeypatch
    ):
        """Regression guard: --board must not be silently overridden.

        Reproduces a real incident — `fw --install --board py32f071` with a live
        Leonardo attached flashed the Leonardo, because the detected board wins
        over --board.
        """
        fm = FirmwareManager(config_manager=MagicMock())
        monkeypatch.setattr(
            fm,
            "check_current_firmware",
            lambda *a, **kw: ("/dev/ttyACM0", "3.3.0b11", "leonardo"),
        )
        monkeypatch.setattr(
            fm,
            "_install_firmware",
            lambda **kw: pytest.fail("installed despite a board conflict"),
        )
        assert (
            fm.manage_firmware_update(
                install_flag=True, board_override="py32f071", board_explicit=True
            )
            is False
        )

    def test_default_board_still_yields_to_detection(self, monkeypatch):
        """The default --board=uno must keep deferring to the detected board."""
        fm = FirmwareManager(config_manager=MagicMock())
        monkeypatch.setattr(
            fm,
            "check_current_firmware",
            lambda *a, **kw: ("/dev/ttyACM0", "3.3.0b11", "leonardo"),
        )
        monkeypatch.setattr(
            fm, "fetch_release_info", lambda **kw: ("3.3.0b11", "http://x/fw.hex")
        )
        # Up to date and not forced: returns True without installing.
        monkeypatch.setattr(
            fm, "_install_firmware", lambda **kw: pytest.fail("should not install")
        )
        assert (
            fm.manage_firmware_update(install_flag=True, board_override="uno") is True
        )

    def test_avr_path_is_not_routed_to_dfu(self, monkeypatch):
        fm = FirmwareManager(config_manager=MagicMock())
        called = {}

        def fake_avrdude(**kwargs):
            called["avrdude"] = kwargs
            return True

        monkeypatch.setattr(fm, "_install_with_avrdude", fake_avrdude)
        monkeypatch.setattr(
            fm, "_install_with_dfu", lambda *a, **kw: pytest.fail("DFU used for AVR")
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


class TestMicroPetalHidIspInstall:
    """MicroPetal Uno installs over the PY32 ROM USB-HID loader, not DFU."""

    @pytest.fixture(autouse=True)
    def _prerelease_cli(self, monkeypatch):
        monkeypatch.setattr("firestarter.__version__", "3.3.0b20")

    def _manager(self, monkeypatch, identity, loader_ready=True):
        fm = FirmwareManager(config_manager=MagicMock())
        monkeypatch.setattr(fm, "check_current_firmware", lambda *a, **kw: identity)
        monkeypatch.setattr(
            fm, "fetch_release_info", lambda **kw: ("3.3.0b12", "http://x/fw.hex")
        )
        monkeypatch.setattr(
            FirmwareManager, "_hid_isp_loader_ready", staticmethod(lambda: loader_ready)
        )
        monkeypatch.setattr(fm, "_download_firmware_file", lambda url: "/tmp/fw.hex")
        monkeypatch.setattr(
            fm, "_install_with_dfu", lambda *a, **kw: pytest.fail("DFU attempted")
        )
        monkeypatch.setattr(
            fm, "_install_with_avrdude", lambda **kw: pytest.fail("avrdude attempted")
        )
        self.installed: list[tuple] = []
        monkeypatch.setattr(
            fm,
            "_install_with_hid_isp",
            lambda path, board: self.installed.append((path, board)) or True,
        )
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
            board_override="micropetal_uno",
            board_explicit=True,
        )
        assert ok is True
        assert self.installed == [("/tmp/fw.hex", "micropetal_uno")]

    def test_no_loader_is_refused_before_the_download(self, monkeypatch, caplog):
        fm = self._manager(monkeypatch, (None, None, None), loader_ready=False)
        monkeypatch.setattr(
            fm, "_download_firmware_file", lambda url: pytest.fail("downloaded")
        )
        ok = fm.manage_firmware_update(
            install_flag=True, board_override="micropetal_uno", board_explicit=True
        )
        assert ok is False
        assert self.installed == []

    def test_version_check_reports_up_to_date(self, monkeypatch, caplog):
        fm = self._manager(monkeypatch, ("/dev/ttyACM0", "3.3.0b12", "micropetal_uno"))
        with caplog.at_level("INFO"):
            assert fm.manage_firmware_update() is True
        assert "already up to date" in caplog.text

    def test_version_check_explains_the_loader_and_does_not_prompt(
        self, monkeypatch, caplog
    ):
        fm = self._manager(monkeypatch, ("/dev/ttyACM0", "3.3.0b11", "micropetal_uno"))
        monkeypatch.setattr(
            firmware.Confirm, "ask", lambda *a, **kw: pytest.fail("prompted")
        )
        with caplog.at_level("INFO"):
            assert fm.manage_firmware_update() is True
        assert "3.3.0b12" in caplog.text
        assert "BOOT jumper" in caplog.text
        assert firmware.MICROPETAL_WIKI_URL in caplog.text
        assert self.installed == []

    def test_library_install_call_routes_to_hid_isp(self, monkeypatch):
        fm = self._manager(monkeypatch, (None, None, None))
        assert fm._install_firmware(
            hex_file_path="/tmp/fw.hex",
            board="micropetal_uno",
            avrdude_path_override=None,
            avrdude_config_override=None,
            target_port="/dev/ttyACM0",
        )
        assert self.installed == [("/tmp/fw.hex", "micropetal_uno")]

    def test_micropetal_accepts_hex_and_bin_assets(self):
        assert firmware.asset_candidates("micropetal_uno") == [
            "firestarter_micropetal_uno.hex",
            "firestarter_micropetal_uno.bin",
        ]


class TestLibusbMissing:
    """pyusb imports, but finds no libusb backend: the operator gets the
    install hint, not pyusb's bare `NoBackendError`."""

    @staticmethod
    def _usb_without_backend():
        class NoBackendError(ValueError):
            pass

        def find(**_kwargs):
            raise NoBackendError("No backend available")

        core = types.SimpleNamespace(NoBackendError=NoBackendError, find=find)
        return types.SimpleNamespace(core=core, util=types.SimpleNamespace())

    def test_no_backend_raises_libusb_missing_error(self, monkeypatch):
        monkeypatch.setattr(py32_dfu, "_require_usb", self._usb_without_backend)
        with pytest.raises(py32_dfu.LibusbMissingError) as excinfo:
            py32_dfu.find_dfu_interfaces()
        message = str(excinfo.value)
        assert "libusb" in message
        assert "apt install libusb-1.0-0" in message
        assert "brew install libusb" in message
        assert isinstance(excinfo.value.__cause__, ValueError)

    def test_libusb_missing_error_is_a_dfu_error(self):
        """`firmware.py` converts every `DfuError` to an operator message."""
        assert issubclass(py32_dfu.LibusbMissingError, py32_dfu.DfuError)
