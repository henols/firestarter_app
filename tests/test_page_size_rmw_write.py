"""Protocol 0x05 unaligned writes run as a host read-modify-write."""

import os
from unittest.mock import patch

import pytest

from firestarter.config import ConfigManager
from firestarter.database import EpromDatabase
from firestarter.eprom_operations import EpromOperator
from firestarter.exceptions import PageAlignmentError

_PAGE = 128
_CHIP = bytes((i * 7 + 3) & 0xFF for i in range(0x40000))


def _w29c020() -> dict:
    db = EpromDatabase(skip_local_override=True)
    data = dict(db.convert_to_programmer(db.get_eprom("W29C020")))
    assert data["page-size"] == _PAGE
    return data


def _fake_read(reads, fail_on=None):
    def read(
        self,
        name,
        data,
        output_file,
        operation_flags=0,
        address_str=None,
        size_str=None,
    ):
        start = int(address_str, 16)
        size = int(size_str)
        reads.append((start, size))
        if fail_on is not None and len(reads) == fail_on:
            return False
        with open(output_file, "wb") as f:
            f.seek(start)  # like read_eprom: data lands at its chip address
            f.write(_CHIP[start : start + size])
        return True

    return read


def _run(tmp_path, start, payload, fail_on=None, data=None):
    src = tmp_path / "in.bin"
    src.write_bytes(payload)
    reads: list = []
    writes: list = []
    orig = EpromOperator.write_eprom

    def fake_write(self, name, d, path, *args, **kwargs):
        if writes or getattr(fake_write, "inner", False):
            with open(path, "rb") as f:
                writes.append((kwargs.get("address_str"), f.read(), path))
            return True
        fake_write.inner = True
        try:
            return orig(self, name, d, path, *args, **kwargs)
        finally:
            fake_write.inner = False

    op = EpromOperator(ConfigManager())
    with (
        patch.object(EpromOperator, "read_eprom", _fake_read(reads, fail_on)),
        patch.object(EpromOperator, "write_eprom", fake_write),
    ):
        result = op.write_eprom(
            "W29C020", data or _w29c020(), str(src), address_str=hex(start)
        )
    return result, reads, writes


def test_unaligned_start_and_length_are_spliced(tmp_path):
    payload = b"\xaa" * 200
    ok, reads, writes = _run(tmp_path, 0x40, payload)
    assert ok is True
    assert reads == [(0x00, 0x40), (0x40 + 200, 384 - 0x40 - 200)]
    ((addr, content, path),) = writes
    assert addr == "0x0"
    expected = _CHIP[0:0x40] + payload + _CHIP[0x40 + 200 : 384]
    assert content == expected
    assert len(content) % _PAGE == 0
    assert not os.path.exists(path)


def test_partial_length_only_reads_the_tail(tmp_path):
    payload = b"\x11" * 64
    ok, reads, writes = _run(tmp_path, 0x100, payload)
    assert ok is True
    assert reads == [(0x140, 64)]
    assert writes[0][0] == "0x100"
    assert writes[0][1] == payload + _CHIP[0x140:0x180]


def test_unaligned_start_only_reads_the_head(tmp_path):
    payload = b"\x22" * 64
    ok, reads, writes = _run(tmp_path, 0x40, payload + b"\x22" * 64)
    assert ok is True
    assert reads == [(0, 0x40), (0x40 + 128, 0x40)]
    assert (
        writes[0][1] == _CHIP[0:0x40] + payload * 1 + b"\x22" * 64 + _CHIP[0xC0:0x100]
    )


def test_failed_head_read_writes_nothing(tmp_path):
    ok, reads, writes = _run(tmp_path, 0x40, b"\xaa" * 10, fail_on=1)
    assert ok is False
    assert len(reads) == 1
    assert writes == []


def test_failed_tail_read_writes_nothing(tmp_path):
    ok, reads, writes = _run(tmp_path, 0x40, b"\xaa" * 10, fail_on=2)
    assert ok is False
    assert len(reads) == 2
    assert writes == []


def test_aligned_write_does_no_reads(tmp_path):
    ok, reads, writes = _run(tmp_path, 0x80, b"\x33" * 128)
    assert reads == []
    assert writes == []


def test_aligned_end_past_chip_size_is_refused(tmp_path):
    data = _w29c020()
    size = data["memory-size"]
    src = tmp_path / "in.bin"
    src.write_bytes(b"\x01" * 10)
    op = EpromOperator(ConfigManager())
    with patch.object(EpromOperator, "read_eprom") as read:
        with pytest.raises(PageAlignmentError):
            op.write_eprom("W29C020", data, str(src), address_str=hex(size - 5))
        read.assert_not_called()
