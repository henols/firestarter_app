"""
Tests for tools/build_db.py::resolve_pinout_key's proto_id=0x08 size fork.

The fork uses the derived boundary `(mem_size - 1).bit_length() <= 18`.
This module pins that boundary against
every real `electrical.size_bytes` value shipped in `chip_database.json`
(eleven distinct values) plus the 262144/262145 boundary pair, so a future
edit to the pin-31 fork reddens immediately instead of silently drifting.
"""

import pytest

from tools import build_db


class TestDerivedSizeBoundaryFork:
    """Covers the `proto_id == 0x08` arm of the 32-pin pinout fork when
    neither sibling `variant_lo` branch applies."""

    _PIN_COUNT = 32
    _VARIANT_NEITHER_SIBLING_FORK = 0x00
    _FLAGS_UNUSED = 0
    _PM_IDX_MIXED_FLASH_EPROM_FAMILY = 5
    _PROTO_ID = 0x08

    _REAL_SIZE_BYTES_AT_OR_UNDER_BOUNDARY = (
        512,
        2048,
        4096,
        8192,
        16384,
        32768,
        65536,
        131072,
        262144,
    )
    _REAL_SIZE_BYTES_OVER_BOUNDARY = (524288, 1048576)

    def _resolve(self, mem_size):
        return build_db.resolve_pinout_key(
            pin_count=self._PIN_COUNT,
            variant=self._VARIANT_NEITHER_SIBLING_FORK,
            flags_int=self._FLAGS_UNUSED,
            pm_idx=self._PM_IDX_MIXED_FLASH_EPROM_FAMILY,
            proto_id=self._PROTO_ID,
            mem_size=mem_size,
        )

    @pytest.mark.parametrize("mem_size", _REAL_SIZE_BYTES_AT_OR_UNDER_BOUNDARY)
    def test_real_size_bytes_at_or_under_boundary_selects_pgm_pin31(self, mem_size):
        assert self._resolve(mem_size) == "DIP32_27C020"

    @pytest.mark.parametrize("mem_size", _REAL_SIZE_BYTES_OVER_BOUNDARY)
    def test_real_size_bytes_over_boundary_selects_address_pin31(self, mem_size):
        assert self._resolve(mem_size) == "DIP32_STD"

    def test_boundary_value_262144_is_inside_the_fork(self):
        assert self._resolve(262144) == "DIP32_27C020"

    def test_boundary_value_262145_is_one_step_past_the_fork(self):
        assert self._resolve(262145) == "DIP32_STD"


class TestDip28_2764FamilyPinMapComesFromInfoicPinMap:
    """infoic.xml <maps> index 21 leaves pin 26 unbonded (2764/27C64) and
    index 22 bonds it as A13 (27128). Within pm_idx 22 only the 27011 rows
    carry pin_map 0x90000c16. The infoic pin_map alone selects the pin map;
    chip size does not."""

    _SIZES = (8192, 16384, 131072)

    def _resolve(self, pin_map_raw, mem_size):
        return build_db.resolve_pinout_key(
            pin_count=28,
            variant=0x13,
            flags_int=0,
            pm_idx=pin_map_raw & 0xFF,
            proto_id=0x07,
            mem_size=mem_size,
            pin_map_raw=pin_map_raw,
        )

    @pytest.mark.parametrize("mem_size", _SIZES)
    @pytest.mark.parametrize(
        ("pin_map_raw", "key"),
        [
            (0x00006F15, "DIP28_2764"),
            (0x00000C16, "DIP28_27128"),
            (0x90000C16, "DIP28_27011"),
        ],
    )
    def test_pin_map_selects_the_key_at_every_size(self, pin_map_raw, key, mem_size):
        assert self._resolve(pin_map_raw, mem_size) == key

    @pytest.mark.parametrize("key", sorted(build_db._2764_FAMILY))
    def test_erasable_2764_family_row_is_still_promoted_to_0x0d(self, key):
        assert build_db.classify(1, 0x07, 21, 0x10, key, 8192) == (
            "EEPROM",
            0x0D,
            key,
        )


def _zif_mask(spec):
    """ZIF pin set of an infoic.xml <maps> mask, written as "a-b,c" ranges."""
    pins = set()
    for part in spec.split(","):
        lo, _, hi = part.partition("-")
        pins.update(range(int(lo), int(hi or lo) + 1))
    return frozenset(pins)


# Masks copied from infoic.xml <maps> (reference revision a8efaedc).
_MAP_9 = _zif_mask("2-15,25-37,39-40")  # 28C512/28C010, 29F010, 28F010
_MAP_10 = _zif_mask("1-15,25-37,39-40")  # 27C010
_MAP_18 = _zif_mask("3-13,27-34,36-37,39-40")  # 28C16/28C17


class TestInfoicConnectivity:
    """infoic.xml <maps> gives the bonded pins of each chip. Address pins it
    leaves unbonded become the row's nc_pins; a control or data pin it leaves
    unbonded is a wrong pin map."""

    def test_zif_mask_maps_to_chip_pins_of_a_top_justified_part(self):
        bonded = build_db.bonded_chip_pins(_MAP_10, 32)
        assert 30 not in bonded
        assert {1, 2, 31, 32} <= bonded

    @pytest.mark.parametrize(
        ("key", "mask", "pin_count", "nc"),
        [
            ("DIP32_27C020", _MAP_10, 32, [30]),
            ("DIP32_28C040", _MAP_9, 32, [30, 1]),
            ("DIP28_28C64", _MAP_18, 28, [23, 2]),
        ],
    )
    def test_unbonded_address_pins_become_nc_pins(self, key, mask, pin_count, nc):
        bonded = build_db.bonded_chip_pins(mask, pin_count)
        assert build_db.nc_address_pins(key, bonded) == nc

    def test_map_0_carries_no_connectivity(self):
        root = build_db.ET.fromstring(
            "<infoic><maps><map index='0'><gnd>20</gnd><mask></mask></map>"
            "<map index='9'><gnd>16</gnd><mask>2,3</mask></map></maps></infoic>"
        )
        assert build_db.parse_maps(root) == {9: frozenset({2, 3})}

    def test_we_on_an_unbonded_pin_is_reported(self, monkeypatch):
        pinouts = dict(build_db._PINOUTS)
        we_on_30 = {**pinouts["DIP32_28C040"]["pins"], "rw-pin": [30]}
        pinouts["PLANTED"] = {"pins": we_on_30}
        monkeypatch.setattr(build_db, "_PINOUTS", pinouts)
        bonded = build_db.bonded_chip_pins(_MAP_9, 32)
        assert build_db.unbonded_function_pins("PLANTED", bonded) == [30]
        assert build_db.unbonded_function_pins("DIP32_28C040", bonded) == []

    def test_vpp_on_a_pin_the_mask_omits_is_not_reported(self):
        # 28F010 sits on map 9, which omits pin 1, yet pin 1 is its VPP.
        bonded = build_db.bonded_chip_pins(_MAP_9, 32)
        assert 1 not in bonded
        assert build_db.unbonded_function_pins("DIP32_STD", bonded) == []


class TestSram28KeyComesFromAddressWidth:
    """A 28-pin SRAM's pin 26 is A13 at 15 address bits and CS2/NC at 13.
    infoic gives no other field that separates them, so the infoic address
    width chooses the pin map."""

    @pytest.mark.parametrize(
        ("mem_size", "key"),
        [(2048, "DIP28_6264"), (8192, "DIP28_6264"), (32768, "DIP28_28C256")],
    )
    def test_sram28_key_by_width(self, mem_size, key):
        assert build_db.sram28_key(mem_size) == key

    def test_type4_sram_resolves_by_width(self):
        def resolve(variant, mem_size):
            return build_db.resolve_pinout_key(
                28, variant, 0, pm_idx=0, proto_id=0x07, type_int=4, mem_size=mem_size
            )

        assert resolve(0x4100, 8192) == "DIP28_6264"
        assert resolve(0x4126, 8192) == "DIP28_NVRAM_8K"
        assert resolve(0x4126, 32768) == "DIP28_28C256"


class TestNvram8kDoesNotHoldPin26High:
    """Pin 26 is the open-drain IRQ/FT output of the
    M48T59 and NC on the other 13-bit variant_lo 0x26 rows (DS1225(RW),
    BQ4010YMA(RW), FM1608, FM16W08). M48T08 (0x2E, E2 on pin 26) and the 6264
    class (0x00, CS2 on pin 26) keep the map that holds pin 26 high."""

    @pytest.mark.parametrize(
        ("variant_lo", "key"),
        [(0x26, "DIP28_NVRAM_8K"), (0x2E, "DIP28_6264"), (0x00, "DIP28_6264")],
    )
    def test_13_bit_sram_by_variant_lo(self, variant_lo, key):
        assert build_db.sram28_key(8192, variant_lo) == key

    def test_15_bit_sram_ignores_variant_lo(self):
        assert build_db.sram28_key(32768, 0x26) == "DIP28_28C256"

    def test_classify_reroute_keeps_the_variant(self):
        """classify() re-routes a 28-pin SRAM row with an EPROM protocol through
        sram28_key(); it must pass variant_lo on."""
        _, algorithm, key = build_db.classify(
            4, 0x07, 0, 0, "DIP28_6264", 8192, variant_lo=0x26
        )
        assert (algorithm, key) == (0x28, "DIP28_NVRAM_8K")


class TestAt29c256HasWeOnPin1:
    """The only 28-pin pin-map-0 protocol 0x05 rows are
    AT29C256 and AT29LV256, with WE on pin 1 and A14 on pin 27."""

    def test_resolves_to_its_own_map(self):
        key = build_db.resolve_pinout_key(
            28, 0x7701, 0, pm_idx=0, proto_id=0x05, type_int=1, mem_size=32768
        )
        assert key == "DIP28_AT29C256"

    def test_the_map_has_we_on_pin_1_and_a14_on_pin_27(self):
        pins = build_db._PINOUTS["DIP28_AT29C256"]["pins"]
        assert pins["rw-pin"] == [1]
        assert pins["address-bus-pins"][14] == 27


class TestThirtyTwoPinSram:
    """A 32-pin SRAM has WE on pin 29, A14 on
    pin 3 and A15 on pin 31. Pin 30 is held high at 17 address bits or fewer,
    except on a protocol 0x0E row, where it can be an open-drain output."""

    @pytest.mark.parametrize(
        ("mem_size", "key"),
        [
            (65536, "DIP32_SRAM_CS2"),
            (131072, "DIP32_SRAM_CS2"),
            (262144, "DIP32_SRAM"),
            (524288, "DIP32_SRAM"),
        ],
    )
    def test_type4_resolves_by_width(self, mem_size, key):
        resolved = build_db.resolve_pinout_key(
            32, 0x5100, 0, pm_idx=0, proto_id=0x29, type_int=4, mem_size=mem_size
        )
        assert resolved == key

    @pytest.mark.parametrize(
        ("mem_size", "key"),
        [
            (131072, "DIP32_NVRAM_128K"),
            (524288, "DIP32_SRAM"),
        ],
    )
    def test_protocol_0x0e_does_not_hold_pin_30_high(self, mem_size, key):
        """M48T129Y.pdf p.5: pin 30 is the open-drain IRQ/FT output;
        M48Z129Y.pdf p.4: pin 30 is the open-drain BL output."""
        resolved = build_db.resolve_pinout_key(
            32, 0x5000, 0, pm_idx=0, proto_id=0x0E, type_int=4, mem_size=mem_size
        )
        assert resolved == key

    def test_the_maps_have_the_jedec_sram_pins(self):
        for key in ("DIP32_SRAM", "DIP32_SRAM_CS2", "DIP32_NVRAM_128K"):
            pins = build_db._PINOUTS[key]["pins"]
            assert pins["rw-pin"] == [29], key
            assert pins["address-bus-pins"][14] == 3, key
            assert pins["address-bus-pins"][15] == 31, key
        assert build_db._PINOUTS["DIP32_SRAM_CS2"]["pins"]["static-high-pins"] == [30]
        nvram = build_db._PINOUTS["DIP32_NVRAM_128K"]["pins"]
        assert "static-high-pins" not in nvram
        cs2 = dict(build_db._PINOUTS["DIP32_SRAM_CS2"]["pins"])
        del cs2["static-high-pins"]
        assert nvram == cs2


class TestResetOnPin1:
    """A 0x05/0x06 row whose infoic map bonds pin 1 with
    18 address lines or fewer has /RESET on pin 1, held high on DIP32_29F002."""

    _MAP = 12

    def _resolve(self, bonded, mem_size):
        return build_db.resolve_pinout_key(
            32,
            0x7180,
            0,
            pm_idx=self._MAP,
            proto_id=0x06,
            type_int=1,
            mem_size=mem_size,
            bonded_pins=bonded,
        )

    def test_pin_1_bonded_below_19_lines_is_reset(self):
        assert self._resolve(frozenset({1, 31}), 262144) == "DIP32_29F002"
        assert self._resolve(frozenset({1, 31}), 131072) == "DIP32_29F002"

    def test_pin_1_unbonded_stays_on_the_flash_map(self):
        assert self._resolve(frozenset({31}), 262144) == "DIP32_SST39SF040"

    def test_pin_1_as_a18_stays_on_the_flash_map(self):
        assert self._resolve(frozenset({1, 31}), 524288) == "DIP32_SST39SF040"

    def test_no_mask_keeps_the_flash_map(self):
        assert self._resolve(None, 262144) == "DIP32_SST39SF040"

    def test_the_map_holds_pin_1_high(self):
        pins = build_db._PINOUTS["DIP32_29F002"]["pins"]
        assert pins["static-high-pins"] == [1]
        assert 1 not in pins["address-bus-pins"]


class TestBootBlockRpOnPin30:
    """The protocol 0x10 rows of map 10 with variant_lo
    0x10/0x11 are the 28F001BX class, with RP# on pin 30. The map leaves pin 30
    unbonded, so only variant_lo finds them."""

    @pytest.mark.parametrize(
        ("pm_idx", "variant_lo", "key"),
        [
            (10, 0x10, "DIP32_28F001BX"),
            (10, 0x11, "DIP32_28F001BX"),
            (10, 0x00, "DIP32_28F020"),
            (10, 0x13, "DIP32_28F020"),
            (12, 0x10, "DIP32_28F020"),
        ],
    )
    def test_resolves_by_map_and_variant_lo(self, pm_idx, variant_lo, key):
        resolved = build_db.resolve_pinout_key(
            32,
            0x7B00 | variant_lo,
            0,
            pm_idx=pm_idx,
            proto_id=0x10,
            type_int=1,
            mem_size=131072,
        )
        assert resolved == key

    def test_the_map_holds_pin_30_high(self):
        pins = build_db._PINOUTS["DIP32_28F001BX"]["pins"]
        assert pins["static-high-pins"] == [30]
        assert 30 not in pins["address-bus-pins"]
        assert pins["vpp-pin"] == [1]
        assert pins["rw-pin"] == [31]
