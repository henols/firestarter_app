"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

The host flash map for the MicroPetal Uno install, and the image envelope that
`Py32HidIspFlasher._check_envelope` enforces before anything is erased.

The envelope is bounded on the application region, not on the 128 KiB physical
part size: an image that reaches into the firmware's reserved configuration
region must be refused. The refusal cannot be overridden: no force flag and no
environment escape exist.

The four expected addresses below are written as INDEPENDENT LITERALS that cite
the linker script (`platform/py32f071/linker/PY32F071xB_FLASH.ld`). They are
never imported from `firestarter.py32_image` to build an expectation, so this
module cannot validate the module under test against itself.
"""

from __future__ import annotations

import pytest

from firestarter import py32_image
from firestarter.py32_hid_isp import Py32HidIspFlasher
from firestarter.py32_image import ImageError

_EXPECTED_FLASH_BASE = 0x08000000
_EXPECTED_APP_REGION_SIZE = 122880  # 120 * 1024, LENGTH(FLASH)
_EXPECTED_APP_REGION_END = 0x0801E000  # ORIGIN(CONFIG)
_EXPECTED_CONFIG_REGION_SIZE = 8192  # 8 * 1024, LENGTH(CONFIG)


class TestEnvelopeBehaviour:
    """`_check_envelope` is a static check: it needs no device."""

    def test_exactly_app_region_size_is_accepted(self) -> None:
        """The largest legitimate image (exactly APP_REGION_SIZE bytes at
        FLASH_BASE) must not be refused: a fencepost error would break this."""
        Py32HidIspFlasher._check_envelope(
            py32_image.FLASH_BASE, py32_image.APP_REGION_SIZE
        )

    def test_one_byte_over_app_region_size_is_refused(self) -> None:
        with pytest.raises(ImageError, match="does not fit"):
            Py32HidIspFlasher._check_envelope(
                py32_image.FLASH_BASE, py32_image.APP_REGION_SIZE + 1
            )

    def test_full_part_size_image_is_refused(self) -> None:
        """An image of the physical part size reaches into the configuration
        region, so it is refused."""
        with pytest.raises(ImageError, match="does not fit"):
            Py32HidIspFlasher._check_envelope(
                py32_image.FLASH_BASE, py32_image.FLASH_SIZE
            )

    def test_image_not_at_flash_base_is_refused(self) -> None:
        with pytest.raises(ImageError, match="starts at"):
            Py32HidIspFlasher._check_envelope(py32_image.APP_REGION_END, 1)
        with pytest.raises(ImageError, match="starts at"):
            Py32HidIspFlasher._check_envelope(py32_image.FLASH_BASE - 1, 16)

    def test_zero_length_image_is_refused(self) -> None:
        with pytest.raises(ImageError, match="does not fit"):
            Py32HidIspFlasher._check_envelope(py32_image.FLASH_BASE, 0)

    def test_constants_match_independent_literals(self) -> None:
        assert py32_image.FLASH_BASE == _EXPECTED_FLASH_BASE
        assert py32_image.APP_REGION_SIZE == _EXPECTED_APP_REGION_SIZE
        assert py32_image.APP_REGION_END == _EXPECTED_APP_REGION_END
        assert py32_image.CONFIG_REGION_SIZE == _EXPECTED_CONFIG_REGION_SIZE
        assert (
            py32_image.APP_REGION_END + py32_image.CONFIG_REGION_SIZE
            == py32_image.FLASH_BASE + py32_image.FLASH_SIZE
        )
