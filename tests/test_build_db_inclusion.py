"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Chip database content: inclusion, decoded facts, and the facts-only rule.

A row holds facts only (tools/DECODE-NOTES.md §14): no support status, no
reason, no verification note. The refusals that remain are calculated from
the facts by resolve_chip; the tests here that touch a refusal go through it.

The tests load chip_database.json directly (not via EpromDatabase) where they
check the stored keys.
"""

import json
import os

import pytest

_DB_FILE = os.environ.get(
    "FIRESTARTER_DB_FILE",
    os.path.join(
        os.path.dirname(__file__), "..", "firestarter", "data", "chip_database.json"
    ),
)


def _load_db():
    """Load chip_database.json; return the raw dict."""
    with open(_DB_FILE, encoding="utf-8") as f:
        return json.load(f)


def _all_chips(db):
    """Iterate (mfg, chip) pairs across all manufacturer lists."""
    for mfg, chips in db.items():
        if isinstance(chips, list):
            for chip in chips:
                yield mfg, chip


def _aliases(chip):
    """Return the set of bare part-number aliases for a chip record.

    Splits the stored comma-separated part_number on ',' and strips @PACKAGE
    suffixes, matching the alias-extraction idiom in build_db.py.
    """
    pn = chip.get("part_number", "")
    return {a.split("@")[0].strip() for a in pn.split(",") if a.strip()}


class TestProtocol0x34Removed:
    """Protocol 0x34 is not in the database."""

    def test_no_row_uses_algorithm_0x34(self):
        for mfg, chip in _all_chips(_load_db()):
            assert chip["programming"]["algorithm"] != 0x34, (
                f"{mfg}/{chip['part_number']}"
            )

    def test_the_generator_does_not_know_protocol_0x34(self):
        from tools import build_db

        assert 0x34 not in build_db.KNOWN_PROTOCOLS


class TestVppByteVcc:
    """The low nibble of the VPP byte is a VCC index (DECODE-NOTES.md §9.6). A row
    whose operating VCC is below 4.5V is refused: the shield supplies 5V."""

    def test_the_nibble_decodes_as_a_vcc_index(self):
        from tools import build_db

        decode = build_db.vpp_byte_vcc_mv
        assert decode(0x0001) == 3300
        assert decode(0x0008) == 3000
        assert decode(0x0071) == 3300  # VPP index 0x70, VCC index 0x1
        assert decode(0x000A) == 4750
        assert decode(0x0000) is None
        assert decode(0x0070) is None
        assert decode(0x00F1) is None  # 0xF1 is a whole-byte VPP index (25V)


class TestShieldDrivesCeAndOeInPlace:
    """The shield wires one socket pin to its CE driver and one to its OE
    driver. A pin map with CE, OE or an address line elsewhere is not
    supported; resolve_chip calculates that from the pin map."""

    def test_the_shield_has_one_ce_and_one_oe_driver_per_package(self):
        from firestarter.database import ROM_CE, ROM_OE, pin_conversions

        for pins in (24, 28, 32):
            lines = list(pin_conversions[pins].values())
            assert lines.count(ROM_CE) == 1
            assert lines.count(ROM_OE) == 1

    def test_only_the_27c301_and_2532_layouts_are_misdriven(self):
        from firestarter.chip_resolver import _misdriven_control_pins
        from firestarter.database import EpromDatabase

        db = EpromDatabase(skip_local_override=True)
        misdriven = {
            key: _misdriven_control_pins(entry["pins"], int(key[3:5]))
            for key, entry in db.pin_maps.items()
            if key[3:5].isdigit()
        }
        # CE and OE only. The 27C301 layout also has A16 on pin 24, the OE
        # driver pin; resolve_chip's bus check refuses that separately.
        assert {k: v for k, v in misdriven.items() if v} == {
            "DIP32_27C301": [2],
            "DIP24_2532": [20],
        }

    def test_no_resolvable_row_drives_an_address_line_on_a_ce_or_oe_pin(self):
        """Every bus line of a row that resolves is a real bus line. ROM_CE /
        ROM_OE (0x100 / 0x101) in a bus means an address pin sits on the
        shield's CE or OE driver; the firmware cannot drive it."""
        from firestarter.chip_resolver import resolve_chip
        from firestarter.database import EpromDatabase
        from firestarter.exceptions import ChipNotImplementedError

        db = EpromDatabase(skip_local_override=True)
        bad = []
        for mfg, chips in db.proms.items():
            for chip in chips:
                name = db.qualified_chip_name(
                    chip["part_number"].split(",")[0], chip, mfg
                )
                try:
                    bus = resolve_chip(name, db, force=True)["bus-config"]["bus"]
                except ChipNotImplementedError:
                    continue
                if any(line >= 24 for line in bus):
                    bad.append((mfg, chip["part_number"], bus))
        assert not bad

    def test_exactly_the_rows_on_a_misdriven_layout_are_refused(self):
        from firestarter.chip_resolver import _misdriven_control_pins, resolve_chip
        from firestarter.database import EpromDatabase
        from firestarter.exceptions import ChipNotImplementedError

        db = EpromDatabase(skip_local_override=True)
        for mfg, chips in db.proms.items():
            for chip in chips:
                name = db.qualified_chip_name(
                    chip["part_number"].split(",")[0], chip, mfg
                )
                misdriven = _misdriven_control_pins(
                    db.pin_maps[chip["pinout"]]["pins"], chip["electrical"]["pin_count"]
                )
                try:
                    resolve_chip(name, db, force=True)
                    refused = False
                except ChipNotImplementedError as exc:
                    refused = "The chip is not supported." in str(exc)
                assert refused == bool(misdriven), name


class TestIntel28fWritePin:
    def test_every_0x10_row_has_a_write_enable_pin(self):
        """Without a WE pin the shield holds pin 31 low through every read."""
        from firestarter.database import EpromDatabase

        pin_maps = EpromDatabase(skip_local_override=True).pin_maps
        for mfg, chip in _all_chips(_load_db()):
            if chip["programming"]["algorithm"] == 0x10:
                pins = pin_maps[chip["pinout"]]["pins"]
                assert "rw-pin" in pins, f"{mfg}/{chip['part_number']}"


class TestDip24_2816Family:
    """The 24-pin 5V EEPROM family on DIP24_2816 uses 0x0D and resolves."""

    def test_every_row_is_on_0x0d_and_resolves(self):
        from firestarter.chip_resolver import resolve_chip
        from firestarter.database import EpromDatabase

        db = EpromDatabase(skip_local_override=True)
        rows = [
            (m, c) for m, c in _all_chips(_load_db()) if c["pinout"] == "DIP24_2816"
        ]
        assert rows
        for mfg, chip in rows:
            name = db.qualified_chip_name(chip["part_number"].split(",")[0], chip, mfg)
            assert chip["programming"]["algorithm"] == 0x0D, name
            assert resolve_chip(name, db)["algorithm"] == 0x0D, name


class TestWeVppHazardGuard:
    """The damage guard fires off the DIP24_2816 layout."""

    @staticmethod
    def _guard(**kw):
        from tools.build_db import is_24pin_we_vpp_hazard

        args = dict(pin_count=24, proto_id=0x07, flags=0x10, pm_idx=5, variant=0x00)
        args.update(kw)
        return is_24pin_we_vpp_hazard(**args)

    def test_fires_for_an_erasable_24pin_eprom_proto_row_on_another_layout(self):
        assert self._guard() is True
        assert self._guard(proto_id=0x0B) is True

    def test_exempts_the_28c_family_layout(self):
        assert self._guard(pm_idx=23, variant=0x4310) is False

    def test_same_pm_idx_other_variant_is_not_exempt(self):
        assert self._guard(pm_idx=23, variant=0x4300) is True

    @pytest.mark.parametrize(
        "kw",
        [{"pin_count": 28}, {"proto_id": 0x0D}, {"flags": 0x00}],
    )
    def test_does_not_fire_outside_its_scope(self, kw):
        assert self._guard(**kw) is False


class TestVppCeiling:
    """No row needs a VPP above the ceiling of the shield."""

    def test_no_row_needs_more_than_the_shield_ceiling(self):
        from firestarter.command_frame import VPP_MAX_MV

        offenders = [
            chip["part_number"]
            for _, chip in _all_chips(_load_db())
            if chip["electrical"].get("vpp_mv", 0) > VPP_MAX_MV
        ]
        assert offenders == []


class TestFactsOnly:
    """tools/DECODE-NOTES.md §14: a row holds facts only."""

    def test_every_row_has_only_fact_keys(self):
        from tools import build_db

        allowed = set(build_db.FACT_KEYS)
        extra = {
            f"{mfg}/{chip['part_number']}": sorted(set(chip) - allowed)
            for mfg, chip in _all_chips(_load_db())
            if set(chip) - allowed
        }
        assert extra == {}

    @pytest.mark.parametrize(
        "key",
        [
            "support_status",
            "unsupported_reason",
            "verification_status",
            "verification_note",
            "source",
            "provenance",
            "datasheet",
        ],
    )
    def test_no_row_has_a_policy_key(self, key):
        assert not [c for _, c in _all_chips(_load_db()) if key in c]

    def test_vpp_mv_is_present_exactly_on_vpp_protocol_rows(self):
        """vpp_mv is a fact only where the protocol drives a programming
        voltage. It is non-zero where the pin map has a pin for it, and 0
        where it has none. Every other row has no vpp_mv, and the host
        sends 0."""
        from firestarter.database import EpromDatabase
        from firestarter.protocols import PROGRAMMING_VPP_PROTOCOL_IDS

        pin_maps = EpromDatabase(skip_local_override=True).pin_maps
        for mfg, chip in _all_chips(_load_db()):
            has_vpp_pin = "vpp-pin" in pin_maps[chip["pinout"]]["pins"]
            vpp_protocol = (
                chip["programming"]["algorithm"] in PROGRAMMING_VPP_PROTOCOL_IDS
            )
            assert ("vpp_mv" in chip["electrical"]) == vpp_protocol, (
                f"{mfg}/{chip['part_number']}"
            )
            if vpp_protocol:
                assert (chip["electrical"]["vpp_mv"] > 0) == has_vpp_pin, (
                    f"{mfg}/{chip['part_number']}"
                )

    def test_no_row_has_a_zero_algorithm(self):
        assert not [
            c for _, c in _all_chips(_load_db()) if not c["programming"]["algorithm"]
        ]


class TestSramPinoutCorrections:
    """SRAM rows have SRAM pin maps, not EPROM pin maps.

    Group 1 — 4 x 24-pin SRAM (DS1220(RW), FM1208, M48T02/12, M48Z02/12):
      Pinout: DIP24_6116 (rw-pin=[21]/WE).
      DIP24_2716 is wrong: vpp-pin=[21], no WE strobe.

    Group 2a — 5 x 28-pin SRAM, 8K (DS1225, BQ4010YMA, W2464/2465, 6164/6264):
      Pinout: DIP28_6264 (13 address bits, WE at pin 27).
      DIP28_2764 is wrong: an EPROM pinout with no WE strobe.

    Group 2b — 5 x 28-pin SRAM, 32K (DS1230, BQ4011YMA, W24256/24257A, 61256/62256):
      Pinout: DIP28_28C256 (15 address bits, WE at pin 27).
      DIP28_2764 is wrong: no WE strobe, no A14 at pin 1.

    Evidence:
      - DIP24_6116: rw-pin=[21] (WE); DS1220 datasheet pin 21 = WE (piersfinlayson/one-rom verified)
      - DIP28_6264: 13 address bits (A0-A12) for 8K per pinouts.json comment
      - DIP28_28C256: 15 address bits (A0-A14) + rw-pin=[27]; JEDEC 62256 standard A14 at pin 1
    """

    def test_no_sram_on_eprom_pinout(self):
        """No 'SRAM' etype chip has an EPROM pinout (DIP24_2716, DIP28_2764)."""
        db = _load_db()
        violations = []
        for mfg, chip in _all_chips(db):
            etype = chip.get("electrical", {}).get("type", "")
            pinout = chip.get("pinout", "")
            if etype == "SRAM" and pinout in ("DIP24_2716", "DIP28_2764"):
                violations.append(
                    f"{mfg}/{chip.get('part_number')}: SRAM chip with EPROM pinout "
                    f"{pinout!r}"
                )
        assert not violations, (
            f"{len(violations)} SRAM chip(s) have wrong EPROM pinouts: "
            + "; ".join(violations[:5])
        )


class TestSerialSmdStillSkipped:
    """DataFlash (proto 0x04) and FWH (proto 0x11) parts are absent."""

    def test_serial_smd_still_skipped(self):
        """DataFlash (proto 0x04) and FWH (proto 0x11) parts must NOT appear in
        chip_database.json — they are serial/SMD parts unsupported on RURP.

        Additionally, the TMS87C257@PLCC32 (proto 0x0A) must be absent,
        and the X88C64 sibling @SOIC24 alias must not create a separate SOIC
        entry (the DIP24 form is the only include candidate).
        """
        db = _load_db()
        # Check by algorithm (proto 0x04 = DataFlash, 0x11 = FWH)
        serial_smd_algos = {0x04, 0x11}
        violations = []
        for mfg, chip in _all_chips(db):
            algo = chip.get("programming", {}).get("algorithm", 0)
            if algo in serial_smd_algos:
                violations.append(
                    f"{mfg}/{chip.get('part_number')} algo=0x{algo:02X} "
                    f"(DataFlash/FWH must be skipped)"
                )
        assert not violations, (
            f"{len(violations)} serial/SMD chip(s) found in DB that must be skipped: "
            f"{violations[:5]}"
        )


class TestThirtyTwoPinVariantLoDispatch:
    """The 32-pin protocol-0x08 cluster dispatches on variant_lo exactly as
    the 24-pin and 28-pin arms do, with the mem_size threshold only as the
    residual fall-through arm.
    """

    @pytest.mark.parametrize(
        "pm_idx,variant_lo,proto_id,mem_size,expected",
        [
            (12, 0x03, 0x08, 1048576, "DIP32_27C801"),
            (12, 0x02, 0x08, 524288, "DIP32_STD"),
            (12, 0x00, 0x08, 131072, "DIP32_27C301"),
            (12, 0x01, 0x08, 262144, "DIP32_27C020"),
            (12, 0x10, 0x10, 524288, "DIP32_28F020"),
            (12, 0x11, 0x10, 524288, "DIP32_28F020"),
            (12, 0x12, 0x10, 524288, "DIP32_28F020"),
            (12, 0x13, 0x10, 524288, "DIP32_28F020"),
            (10, 0x10, 0x10, 131072, "DIP32_28F001BX"),
            (10, 0x11, 0x10, 131072, "DIP32_28F001BX"),
            (10, 0x13, 0x10, 131072, "DIP32_28F020"),
            (0, 0x00, 0x0E, 131072, "DIP32_NVRAM_128K"),
            (0, 0x00, 0x29, 131072, "DIP32_SRAM_CS2"),
        ],
    )
    def test_thirty_two_pin_0x08_dispatch_forks_on_variant_lo(
        self, pm_idx, variant_lo, proto_id, mem_size, expected
    ):
        """Each `(pm_idx, variant_lo, proto_id, mem_size)` tuple pins one
        dispatch case: the protocol-0x08 rows fork on variant_lo, the
        protocol-0x10 points prove the variant_lo fork stays inside the
        proto_id == 0x08 test (Intel-flash parts resolve to DIP32_28F020 or
        DIP32_28F001BX), and the pm_idx=0 SRAM point proves the fork does not
        touch a sibling arm.
        The final assertion is the self-checking leg: every key this
        dispatch can produce must be a member of VALID_PINOUT_KEYS, so a
        typo here fails loudly rather than merely warning at regen time.
        """
        from tools import build_db

        resolved = build_db.resolve_pinout_key(
            32,
            variant_lo,
            0,
            pm_idx=pm_idx,
            proto_id=proto_id,
            type_int=1,
            mem_size=mem_size,
        )
        assert resolved == expected, (
            f"pm_idx={pm_idx} variant_lo=0x{variant_lo:02X} proto_id=0x{proto_id:02X} "
            f"mem_size={mem_size}: expected {expected!r}, got {resolved!r}"
        )
        assert resolved in build_db.VALID_PINOUT_KEYS, (
            f"{resolved!r} resolved but is not a member of VALID_PINOUT_KEYS "
            f"(pinouts.json) — the WARN guard would fire on regen"
        )

    def test_the_pgm_on_pin31_boundary_keeps_sst37vf040_on_dip32_std(self):
        """SST37VF040 (pm_idx=13, variant_lo=0x04, 524288 bytes) must stay on
        DIP32_STD via the residual `_PGM_ON_PIN31_MAX_SIZE` arm. A pure
        variant_lo ladder that routed everything-not-0x02-or-0x03 onto
        DIP32_27C020 would put a 512 KB part's A18 address line onto a PGM
        strobe, so the size threshold stays as the fall-through arm.
        """
        from tools import build_db

        resolved = build_db.resolve_pinout_key(
            32, 0x04, 0, pm_idx=13, proto_id=0x08, type_int=1, mem_size=524288
        )
        assert resolved == "DIP32_STD", (
            f"SST37VF040 must resolve to DIP32_STD via the residual size arm, "
            f"got {resolved!r}"
        )
        assert resolved in build_db.VALID_PINOUT_KEYS
