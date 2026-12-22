"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Phase 36 Plan 04 — EpromDatabase unit tests (TEST-03).

Tests use EpromDatabase(skip_local_override=True) to pin against the
packaged chip_database.json only, ignoring ~/.firestarter/database.json.
This is the production change introduced in Phase 36 plan 36-01: the
singleton guard is removed and skip_local_override is added (D-06).

Covers three D-07 surfaces — no find_and_connect and no serial I/O:
  (1) get_eprom: known chip lookup, not-found path.
  (2) convert_to_programmer: key presence + memory-size equality.
  (3) DIP->RURP pin translation: bus config fields for known chip pinouts.

MANDATORY: every data-asserting test constructs
EpromDatabase(skip_local_override=True). Bare EpromDatabase() in tests
that assert specific chip data is forbidden — it would merge
~/.firestarter/database.json if present, causing CI/bench divergence
(RESEARCH Pitfall 4).
"""

import logging

import pytest

from firestarter.database import ROM_CE, ROM_OE, EpromDatabase, pin_conversions


class TestGetEprom:
    """Tests for EpromDatabase.get_eprom() — D-07 surface 1."""

    def test_get_eprom_w27c512_is_found(self):
        """W27C512 must be present in the packaged chip_database.json."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("W27C512")
        assert eprom is not None

    def test_get_eprom_w27c512_memory_size(self):
        """W27C512 is a 64KB device — memory-size must equal 65536."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("W27C512")
        assert eprom is not None
        assert eprom["memory-size"] == 65536  # 64KB

    def test_get_eprom_w27c512_pin_count(self):
        """W27C512 is a DIP-28 package."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("W27C512")
        assert eprom is not None
        assert eprom["pin-count"] == 28

    def test_get_eprom_w27c512_has_bus_config(self):
        """W27C512 has a known pinout and therefore must yield a bus-config."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("W27C512")
        assert eprom is not None
        assert "bus-config" in eprom

    def test_get_eprom_unknown_chip_returns_none(self):
        """Querying a chip that does not exist must return None."""
        db = EpromDatabase(skip_local_override=True)
        result = db.get_eprom("NOTACHIP_XYZ_DOESNOTEXIST_9999")
        assert result is None

    def test_get_eprom_24pin_chip_am2716_found(self):
        """AM2716 is a 24-pin UV-EPROM present in the packaged database."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("AM2716")
        assert eprom is not None
        assert eprom["pin-count"] == 24
        assert eprom["memory-size"] == 2048  # 2KB


class TestConvertToProgrammer:
    """Tests for EpromDatabase.convert_to_programmer() — D-07 surface 2."""

    def test_convert_to_programmer_has_bus_config(self):
        """convert_to_programmer output must include the bus-config key."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("W27C512")
        assert eprom is not None
        config = db.convert_to_programmer(eprom)
        assert "bus-config" in config

    def test_convert_to_programmer_memory_size_matches(self):
        """memory-size in programmer config must equal chip's size in bytes."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("W27C512")
        assert eprom is not None
        config = db.convert_to_programmer(eprom)
        assert config["memory-size"] == 65536  # W27C512 = 64KB

    def test_convert_to_programmer_required_keys_present(self):
        """Programmer config must carry the keys the firmware expects."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("W27C512")
        assert eprom is not None
        config = db.convert_to_programmer(eprom)
        for key in ("memory-size", "algorithm", "pin-count", "vpp_mv", "flags"):
            assert key in config, f"Missing required key: {key}"
        assert "type" not in config

    def test_convert_to_programmer_empty_input_returns_empty(self):
        """convert_to_programmer with None/empty input must return {}."""
        db = EpromDatabase(skip_local_override=True)
        result = db.convert_to_programmer(None)
        assert result == {}
        result_empty = db.convert_to_programmer({})
        assert result_empty == {}

    def test_convert_to_programmer_bus_config_has_bus_list(self):
        """W27C512 bus-config must contain a 'bus' list of RURP line numbers."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("W27C512")
        assert eprom is not None
        config = db.convert_to_programmer(eprom)
        bus_cfg = config["bus-config"]
        assert "bus" in bus_cfg
        assert isinstance(bus_cfg["bus"], list)
        assert len(bus_cfg["bus"]) > 0


class TestDipToRurpPinTranslation:
    """Tests for DIP->RURP pin translation via get_bus_config — D-07 surface 3.

    The translation is performed by database.get_bus_config(), which looks up
    the pinout's address-bus-pins and maps each through pin_conversions[pins].
    Tests assert against the real chip_database.json + pinouts.json data via
    the EpromDatabase(skip_local_override=True) construction seam.
    """

    @pytest.mark.parametrize(
        ("name", "pin_map", "bus_lines"),
        [
            ("TMS2764", "DIP28_2764", 13),
            ("2764", "DIP28_2764", 13),
            ("AM2764A", "DIP28_2764", 13),
            ("TMS27C64", "DIP28_2764", 13),
            ("AM27128A", "DIP28_27128", 14),
            ("TMS27C128", "DIP28_27128", 14),
            ("D27011", "DIP28_27011", 14),
        ],
    )
    def test_2764_family_drives_pgm_as_the_rw_line(self, name, pin_map, bus_lines):
        """PGM (pin 27) must be high for read, so it goes on the wire as rw-pin."""
        db = EpromDatabase(skip_local_override=True)
        chip = db.get_eprom(name)
        assert chip is not None
        assert chip["pin-map"] == pin_map
        assert chip["bus-config"] == {
            "bus": list(range(bus_lines)),
            "rw-pin": pin_conversions[28][27],
            "vpp-pin": pin_conversions[28][1],
        }

    def test_2764_pin_26_is_nc_and_27128_pin_26_is_a13(self):
        db = EpromDatabase(skip_local_override=True)
        assert db.get_pin_map(28, "DIP28_2764")["nc-pin"] == [26]
        assert db.get_pin_map(28, "DIP28_27128")["address-bus-pins"][13] == 26

    @pytest.mark.parametrize(
        ("pins", "expected_rw"),
        [
            ({"pgm-pin": [27]}, 27),
            ({"pgm-pin": 27}, 27),
            ({"pgm-pin": [27], "rw-pin": [1]}, 1),
            ({}, None),
        ],
    )
    def test_rw_line_comes_from_rw_pin_else_pgm_pin(self, pins, expected_rw):
        db = EpromDatabase(skip_local_override=True)
        db.pin_maps["TEST_MAP"] = {
            "pins": {"address-bus-pins": [10, 9, 8, 7, 6, 5, 4, 3], **pins}
        }
        bus_config = db.get_bus_config(28, "TEST_MAP")
        if expected_rw is None:
            assert "rw-pin" not in bus_config
        else:
            assert bus_config["rw-pin"] == pin_conversions[28][expected_rw]

    def test_a_dip28_2764_override_warns_that_the_27128_rows_moved(self, caplog):
        db = EpromDatabase(skip_local_override=True)
        with caplog.at_level(logging.WARNING):
            db._merge_pin_maps(db.pin_maps, {"DIP28_2764": {"name": "mine"}})
        assert "DIP28_27128" in caplog.text

    def test_a_dip32_27c020_override_warns_that_the_27c301_rows_moved(self, caplog):
        db = EpromDatabase(skip_local_override=True)
        with caplog.at_level(logging.WARNING):
            db._merge_pin_maps(db.pin_maps, {"DIP32_27C020": {"name": "mine"}})
        assert "DIP32_27C301" in caplog.text

    def test_27c301_has_oe_on_pin_2_and_a16_on_pin_24(self):
        db = EpromDatabase(skip_local_override=True)
        assert db.get_eprom("MBM27C1000")["pin-map"] == "DIP32_27C301"
        pins = db.get_pin_map(32, "DIP32_27C301")
        assert pins["oe-pin"] == [2]
        assert pins["address-bus-pins"][16] == 24
        jedec = db.get_pin_map(32, "DIP32_27C020")
        assert jedec["oe-pin"] == [24]
        assert jedec["address-bus-pins"][16] == 2

    def test_a_dip32_28c512_eeprom_override_warns_that_it_is_unused(self, caplog):
        db = EpromDatabase(skip_local_override=True)
        with caplog.at_level(logging.WARNING):
            db._merge_pin_maps(db.pin_maps, {"DIP32_28C512_EEPROM": {"name": "x"}})
        assert "DIP32_28C040" in caplog.text

    @pytest.mark.parametrize(
        ("name", "bus_lines"),
        [("CAT28C512", 16), ("AT28C010", 17), ("CAT28C020", 18), ("AT28C040", 19)],
    )
    def test_28c0x0_strobes_we_on_pin_31_with_its_own_address_width(
        self, name, bus_lines
    ):
        """infoic <maps> 9/11/13 bond pin 31, not pin 30: WE is pin 31."""
        db = EpromDatabase(skip_local_override=True)
        chip = db.get_eprom(name)
        assert chip["pin-map"] == "DIP32_28C040"
        assert chip["bus-config"]["rw-pin"] == pin_conversions[32][31]
        assert len(chip["bus-config"]["bus"]) == bus_lines

    @pytest.mark.parametrize(
        ("name", "bus_lines"),
        [("AM27C010", 17), ("AM29F010", 17), ("AM28C17A", 11), ("TMS2764", 13)],
    )
    def test_the_bus_stops_at_the_chips_infoic_address_width(self, name, bus_lines):
        db = EpromDatabase(skip_local_override=True)
        chip = db.get_eprom(name)
        assert len(chip["bus-config"]["bus"]) == bus_lines
        assert chip["memory-size"] == 1 << bus_lines

    @pytest.mark.parametrize("name", ["6164", "W2464", "M48T08"])
    def test_8k_sram_holds_pin_26_high_for_cs2(self, name):
        """Pin 26 is CS2 (active high) on a 6264 and E2 on the M48T08; an
        undriven line would sit low and deselect the part."""
        db = EpromDatabase(skip_local_override=True)
        chip = db.get_eprom(name)
        assert chip["pin-map"] == "DIP28_6264"
        assert chip["bus-config"]["static-high"] == [pin_conversions[28][26]]
        assert len(chip["bus-config"]["bus"]) == 13

    @pytest.mark.parametrize("name", ["FM1608", "DS1225(RW)", "M48T59"])
    def test_8k_nvram_does_not_hold_pin_26_high(self, name):
        """Pin 26 is NC on FM1608 and DS1225, and the open-drain IRQ/FT output
        on the M48T59: the shield must not drive it high (henols/firestarter#286)."""
        db = EpromDatabase(skip_local_override=True)
        chip = db.get_eprom(name)
        assert chip["pin-map"] == "DIP28_NVRAM_8K"
        assert "static-high" not in chip["bus-config"]
        assert len(chip["bus-config"]["bus"]) == 13

    def test_every_24_pin_row_holds_the_vcc_line_high(self):
        """A 24-pin chip's VCC is socket pin 28, bus line 13. On Rev 2.x the pin
        has +5 V only while line 13 is high (henols/firestarter#302)."""
        db = EpromDatabase(skip_local_override=True)
        rows = [e for e in db.get_eproms() if e.get("pin-count") == 24]
        assert {e["pin-map"] for e in rows} >= {
            "DIP24_2816",
            "DIP24_6116",
            "DIP24_2716",
        }
        for e in rows:
            chip = db.get_eprom(e["name"])
            assert chip["bus-config"]["static-high"].count(13) == 1, e["name"]

    @pytest.mark.parametrize(
        ("name", "pin_map", "line"),
        [
            ("AT49F002", "DIP32_29F002", 21),  # /RESET, chip pin 1
            ("AT49F001", "DIP32_29F002", 21),
            ("P28F001BX-T", "DIP32_28F001BX", 20),  # RP#, chip pin 30
            ("CAT28F001P-B", "DIP32_28F001BX", 20),
            ("628128", "DIP32_SRAM_CS2", 20),  # CS2, chip pin 30
        ],
    )
    def test_a_32_pin_control_input_is_held_high(self, name, pin_map, line):
        db = EpromDatabase(skip_local_override=True)
        chip = db.get_eprom(name)
        assert chip["pin-map"] == pin_map
        assert chip["bus-config"]["static-high"] == [line]
        assert line not in chip["bus-config"]["bus"]

    def test_32_pin_sram_has_we_on_chip_pin_29(self):
        """henols/firestarter#314: WE on pin 29 (line 14), A14 on pin 3
        (line 15), A15 on pin 31 (line 22)."""
        db = EpromDatabase(skip_local_override=True)
        chip = db.get_eprom("628512")
        assert chip["pin-map"] == "DIP32_SRAM"
        bus = chip["bus-config"]["bus"]
        assert chip["bus-config"]["rw-pin"] == pin_conversions[32][29]
        assert bus[14] == pin_conversions[32][3]
        assert bus[15] == pin_conversions[32][31]

    def test_32k_sram_keeps_pin_26_as_a13(self):
        db = EpromDatabase(skip_local_override=True)
        chip = db.get_eprom("FM1808")
        assert chip["pin-map"] == "DIP28_28C256"
        assert "static-high" not in chip["bus-config"]

    def test_dip28_w27c512_bus_has_16_lines(self):
        """W27C512 has 16 address lines (A0-A15) — bus list must have 16 entries."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("W27C512")
        assert eprom is not None
        # W27C512 is 64KB = 16 address bits
        bus = eprom["bus-config"]["bus"]
        assert len(bus) == 16

    def test_dip28_w27c512_bus_lines_are_rurp_lines(self):
        """All bus entries for DIP28 W27C512 must be valid RURP line numbers.

        The DIP28_27512 address-bus-pins translate through pin_conversions[28]:
        pins [10,9,8,7,6,5,4,3,25,24,21,23,2,26,27,1] -> RURP lines [0..15].
        """
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("W27C512")
        assert eprom is not None
        bus = eprom["bus-config"]["bus"]
        # All lines must be valid RURP bus line numbers (in pin_conversions[28] values)
        valid_rurp_lines = set(pin_conversions[28].values()) - {ROM_CE, ROM_OE}
        for line in bus:
            assert line in valid_rurp_lines, (
                f"RURP line {line} not a valid DIP28 RURP bus line"
            )

    def test_dip28_w27c512_full_address_range(self):
        """DIP28_27512 maps all 16 address pins to RURP lines 0-15 contiguously."""
        db = EpromDatabase(skip_local_override=True)
        bus_config = db.get_bus_config(28, "DIP28_27512")
        assert bus_config is not None
        assert "bus" in bus_config
        # The 16 DIP28 address lines must map to RURP lines 0-15 (sorted)
        assert sorted(bus_config["bus"]) == list(range(16))

    def test_dip24_am2716_bus_has_11_lines(self):
        """AM2716 (2KB) has 11 address lines — bus list must have 11 entries."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("AM2716")
        assert eprom is not None
        bus = eprom["bus-config"]["bus"]
        assert len(bus) == 11  # 2KB = 2^11

    def test_dip24_am2716_has_vpp_pin_in_bus_config(self):
        """DIP24_2716 pinout has a dedicated VPP pin — bus-config must include vpp-pin."""  # noqa: E501
        db = EpromDatabase(skip_local_override=True)
        bus_config = db.get_bus_config(24, "DIP24_2716")
        assert bus_config is not None
        assert "vpp-pin" in bus_config

    def test_dip24_am2716_has_static_high_in_bus_config(self):
        """DIP24_2716 has VCC at DIP32 socket position 28 (bus line 13) — must appear in static-high."""  # noqa: E501
        db = EpromDatabase(skip_local_override=True)
        bus_config = db.get_bus_config(24, "DIP24_2716")
        assert bus_config is not None
        assert "static-high" in bus_config
        # DIP24 VCC (pin 24) maps to RURP line 13 (per pin_conversions[24])
        assert 13 in bus_config["static-high"]

    def test_pin_conversions_module_constant_dip28(self):
        """Module-level pin_conversions[28] maps DIP28 pins to RURP lines correctly."""
        conv = pin_conversions[28]
        # Key address line pin numbers and their expected RURP lines
        assert conv[10] == 0  # A0 -> RURP 0
        assert conv[9] == 1  # A1 -> RURP 1
        assert conv[1] == 15  # A15 -> RURP 15

    def test_unknown_pinout_returns_none(self):
        """get_bus_config for an unknown pinout key must return None."""
        db = EpromDatabase(skip_local_override=True)
        result = db.get_bus_config(28, "NONEXISTENT_PINOUT_XYZ")
        assert result is None


class TestErasableFlag:
    """D-03 — info-flags bit 0x10 (electrically erasable) must fire for EEPROM family.

    W27C512 has electrical.type="EEPROM" (not "Flash/EEPROM").  Before the fix
    the condition in _map_data was an exact match against "Flash/EEPROM" only, so
    W27C512 never got the erasable bit.  After the fix the condition must cover
    both "EEPROM" and "Flash/EEPROM".
    """

    def test_w27c512_info_flags_has_erasable_bit(self):
        """W27C512 (electrical.type='EEPROM') must have info-flags bit 0x10 set."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("W27C512")
        assert eprom is not None
        assert eprom.get("info-flags", 0) & 0x10, (
            "W27C512 info-flags bit 0x10 (electrically erasable) must be set"
        )

    def test_2764_info_flags_no_erasable_bit(self):
        """2764 (electrical.type='UV-EPROM') must NOT have info-flags bit 0x10."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("2764")
        assert eprom is not None
        assert not (eprom.get("info-flags", 0) & 0x10), (
            "2764 UV-EPROM info-flags bit 0x10 must NOT be set"
        )

    def test_27c256_info_flags_no_erasable_bit(self):
        """27C256 (electrical.type='UV-EPROM') must NOT have info-flags bit 0x10."""
        db = EpromDatabase(skip_local_override=True)
        eprom = db.get_eprom("27C256")
        assert eprom is not None
        assert not (eprom.get("info-flags", 0) & 0x10), (
            "27C256 UV-EPROM info-flags bit 0x10 must NOT be set"
        )


class TestConstructionSeam:
    """Tests for the skip_local_override constructor seam (D-06).

    One test constructs EpromDatabase(skip_local_override=False) (the
    production default) and asserts construction succeeds WITHOUT asserting
    specific chip values — confirming the production merge path loads cleanly
    regardless of whether ~/.firestarter/database.json is present.
    (RESEARCH § Meta-Validation "Unsampled" note.)
    """

    def test_skip_local_override_true_construction_succeeds(self):
        """EpromDatabase(skip_local_override=True) must construct without error."""
        db = EpromDatabase(skip_local_override=True)
        assert db.proms  # packaged chip_database.json must not be empty
        assert db.pin_maps  # packaged pinouts.json must not be empty

    def test_skip_local_override_false_construction_succeeds(self):
        """EpromDatabase(skip_local_override=False) must construct without error.

        This confirms the production merge path (which may read ~/.firestarter/)
        loads cleanly. Does NOT assert specific chip values because the local
        override may add/modify chips on the operator's machine.
        """
        db = EpromDatabase(skip_local_override=False)
        # Only assert the database is non-empty — not specific chip values.
        assert db.proms
        assert db.pin_maps

    def test_two_instances_are_independent(self):
        """After de-singleton, two EpromDatabase instances must be independent objects."""  # noqa: E501
        db1 = EpromDatabase(skip_local_override=True)
        db2 = EpromDatabase(skip_local_override=True)
        assert db1 is not db2
        # Mutating one must not affect the other
        original_len = len(db1.proms)
        db2.proms["_TEST_MANUFACTURER_"] = []
        assert len(db1.proms) == original_len
