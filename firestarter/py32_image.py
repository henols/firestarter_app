"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

PY32F071 flash map and firmware image loading, for the MicroPetal Uno install
over the ROM USB-HID loader (`py32_hid_isp.py`).

The flash map mirrors the firmware linker script
`platform/py32f071/linker/PY32F071xB_FLASH.ld`:

* The application region is the bottom `APP_REGION_SIZE` bytes from
  `FLASH_BASE`.
* The top `CONFIG_REGION_SIZE` bytes (from `APP_REGION_END`) hold the saved
  configuration. An install never writes them.

`FLASH_SIZE` is the physical part size. Do not use it to bound an image.
tests/test_py32_flash_map_host.py parses the linker script directly rather
than trusting this comment.
"""

from __future__ import annotations

FLASH_BASE = 0x08000000
FLASH_SIZE = 128 * 1024  # physical part size — do not use for the envelope
APP_REGION_SIZE = 120 * 1024  # mirrors LENGTH(FLASH) in the linker script
APP_REGION_END = FLASH_BASE + APP_REGION_SIZE  # mirrors ORIGIN(CONFIG)
CONFIG_REGION_SIZE = 8 * 1024  # mirrors LENGTH(CONFIG), the Sector 15 reservation


class ImageError(Exception):
    """The firmware image could not be read, or is not safe to write."""


def load_image(path: str) -> tuple[int, bytes]:
    """Load a firmware image, returning ``(base_address, payload)``.

    Accepts Intel HEX (`.hex`) and raw binary (`.bin`). HEX carries its own load
    address; a raw binary is assumed to start at `FLASH_BASE`. Gaps inside a HEX
    file are padded with `0xFF` (erased-flash value), so the returned payload is
    always contiguous.

    Both extensions are accepted: a release publishes `.hex`, and a local CMake
    build also writes `.bin`.
    """
    lowered = path.lower()
    if lowered.endswith(".hex"):
        return parse_intel_hex(_read_text(path))
    with open(path, "rb") as handle:
        payload = handle.read()
    if not payload:
        raise ImageError(f"Firmware image is empty: {path}")
    return FLASH_BASE, payload


def _read_text(path: str) -> str:
    with open(path, encoding="ascii", errors="strict") as handle:
        return handle.read()


def parse_intel_hex(text: str) -> tuple[int, bytes]:
    """Parse Intel HEX into ``(base_address, contiguous_payload)``.

    Supports record types 00 (data), 01 (EOF), 02 (extended segment address),
    04 (extended linear address). Record type 05 (start linear address) is
    accepted and ignored — it carries an entry point, not data.
    """
    chunks: list[tuple[int, bytes]] = []
    upper = 0

    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if not line.startswith(":"):
            raise ImageError(f"Intel HEX line {lineno} does not start with ':'")
        try:
            record = bytes.fromhex(line[1:])
        except ValueError as exc:
            raise ImageError(
                f"Intel HEX line {lineno} is not valid hex: {exc}"
            ) from exc
        if len(record) < 5:
            raise ImageError(f"Intel HEX line {lineno} is too short")

        count, offset_hi, offset_lo, rectype = (
            record[0],
            record[1],
            record[2],
            record[3],
        )
        data = record[4:-1]
        if len(data) != count:
            raise ImageError(
                f"Intel HEX line {lineno}: byte count {count} != payload {len(data)}"
            )
        if (sum(record[:-1]) + record[-1]) & 0xFF:
            raise ImageError(f"Intel HEX line {lineno}: checksum mismatch")

        offset = (offset_hi << 8) | offset_lo
        if rectype == 0x00:
            chunks.append((upper + offset, data))
        elif rectype == 0x01:
            break
        elif rectype == 0x04:
            if len(data) != 2:
                raise ImageError(f"Intel HEX line {lineno}: bad type-04 record")
            upper = ((data[0] << 8) | data[1]) << 16
        elif rectype == 0x02:
            if len(data) != 2:
                raise ImageError(f"Intel HEX line {lineno}: bad type-02 record")
            upper = ((data[0] << 8) | data[1]) << 4
        elif rectype == 0x05:
            continue
        else:
            raise ImageError(
                f"Intel HEX line {lineno}: unsupported record type 0x{rectype:02X}"
            )

    if not chunks:
        raise ImageError("Intel HEX file contains no data records")

    base = min(addr for addr, _ in chunks)
    end = max(addr + len(payload) for addr, payload in chunks)
    buffer = bytearray(b"\xff" * (end - base))
    for addr, payload in chunks:
        buffer[addr - base : addr - base + len(payload)] = payload
    return base, bytes(buffer)
