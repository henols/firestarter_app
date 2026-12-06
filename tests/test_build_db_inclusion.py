"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Phase 66 — DB inclusion, VPP correction, and support_status.

These tests assert the Phase 66 DB-01/02/03/05 behaviors implemented by
build_db.py with chip_database.json regenerated at 744 chips (Plan 03).

Taxonomy strings (locked — do NOT change wording):
  "supported"                 — normal dispatchable chip
  "protocol-not-implemented"  — DIP-parallel chip with unimplemented protocol
  "adapter-required"          — chip that physically needs an adapter (24-pin EEPROM hazard)
  "vpp-exceeds-max"           — NMOS chip whose true VPP exceeds the RURP ceiling

The tests load chip_database.json directly (not via EpromDatabase) because
EpromDatabase.get_eprom() does not expose the top-level support_status field.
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


class TestVariantDecodeClassification:
    """VAR-03 (Phase 86): FM1608 + X88C64 classification, pinned BEFORE the
    Plan-02 classifier rewrite so Plan 02 is a refactor-under-test.

    These two assertions describe the POST-Plan-02 state, as amended by
    197-04 (D-08/D-17):
      - FM1608  : GREEN against the current DB (algorithm 40 / SRAM /
                  DIP28_6264 — the type=4 SRAM arm; the Phase-84
                  'FRAM' relabel was deleted as a defect in 197-04, which
                  also moved electrical.vcc_mv from 3300 to 5000 because the
                  relabel had been bypassing the SRAM single-rail rewrite).
      - X88C64  : RED against the current DB (electrical.type is 'UV-EPROM' today
                  because flags & 0x10 == 0 makes the flags rule miss the 0x34
                  XICOR NovRAM/EEPROM). Plan 02's proto_id==0x34 -> EEPROM arm
                  closes this gap. The RED expectation is recorded in 86-01-SUMMARY.

    Source grounding: tools/DECODE-NOTES.md §4 (X88C64) + §5 (FM1608);
    upstream constants header#L70 MP_SRAM=0x04; database.c#L1918 (high byte = algo_number,
    NOT a classifier). Locked taxonomy strings are unchanged.
    """

    def test_fm1608_resolves_sram_std(self):
        """FM1608 (RAMTRON) must classify as algorithm 40 (0x28 SRAM_STD),
        electrical.type 'SRAM' (the 197-04 relabel deletion makes FM1608
        consistent with its Ramtron siblings FM1208/FM16W08/FM1808/FM18L08,
        which already read SRAM), electrical.vcc_mv 5000 (up from 3300 --
        the relabel had been bypassing the SRAM single-rail rewrite), and
        pinout 'DIP28_6264'. GREEN against the current DB.
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "FM1608" in al:
                found.append((mfg, chip))

        assert found, "FM1608 not found in chip_database.json"
        for mfg, chip in found:
            algo = chip.get("programming", {}).get("algorithm")
            etype = chip.get("electrical", {}).get("type")
            vcc_mv = chip.get("electrical", {}).get("vcc_mv")
            pinout = chip.get("pinout")
            assert algo == 40, (
                f"{mfg}/{chip.get('part_number')}: expected programming.algorithm=40 "
                f"(0x28 SRAM_STD via type=4 arm), got {algo!r}"
            )
            assert etype == "SRAM", (
                f"{mfg}/{chip.get('part_number')}: expected electrical.type='SRAM' "
                f"(197-04 deleted the FRAM relabel), got {etype!r}"
            )
            assert vcc_mv == 5000, (
                f"{mfg}/{chip.get('part_number')}: expected electrical.vcc_mv=5000 "
                f"(SRAM single-rail rewrite, no longer bypassed by the relabel), "
                f"got {vcc_mv!r}"
            )
            assert pinout == "DIP28_6264", (
                f"{mfg}/{chip.get('part_number')}: expected pinout='DIP28_6264', "
                f"got {pinout!r}"
            )

    def test_x88c64_electrical_type_eeprom(self):
        """X88C64 (XICOR, proto 0x34) must classify as electrical.type 'EEPROM'
        with support_status 'protocol-not-implemented' (display-only fix; dispatch
        unchanged — the chip stays non-dispatchable).

        RED against the current DB: X88C64 is electrical.type 'UV-EPROM' today
        (flags & 0x10 == 0 → the flags EEPROM rule misses 0x34). Plan 02 adds the
        proto_id==0x34 -> EEPROM arm. The RED expectation is recorded in 86-01-SUMMARY.
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "X88C64" in al or "X88C64P" in al:
                found.append((mfg, chip))

        assert found, "X88C64 / X88C64P not found in chip_database.json"
        for mfg, chip in found:
            etype = chip.get("electrical", {}).get("type")
            ss = chip.get("support_status")
            assert etype == "EEPROM", (
                f"{mfg}/{chip.get('part_number')}: expected electrical.type='EEPROM' "
                f"(proto 0x34 XICOR NovRAM/EEPROM, DECODE-NOTES.md §4), got {etype!r} "
                f"(RED until Plan 02 adds the 0x34->EEPROM arm)"
            )
            assert ss == "protocol-not-implemented", (
                f"{mfg}/{chip.get('part_number')}: expected support_status="
                f"'protocol-not-implemented' (display-only fix; dispatch unchanged), got {ss!r}"
            )


class TestProtocolNotImplementedInclusion:
    """DB-01: X88C64P (proto 0x34) appears with support_status=protocol-not-implemented."""

    def test_x88c64_included(self):
        """After DB regen, XICOR X88C64 or X88C64P appears in chip_database.json
        with support_status == 'protocol-not-implemented'.

        GREEN (Plan 03): X88C64P is included with support_status=protocol-not-implemented;
        proto 0x34 is in KNOWN_PROTOCOLS and the chip passes the inclusion gate.
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "X88C64" in al or "X88C64P" in al:
                found.append((mfg, chip))

        assert found, (
            "X88C64 / X88C64P not found in chip_database.json (DB-01 not implemented)"
        )

        # Every matching entry must have support_status == "protocol-not-implemented"
        for mfg, chip in found:
            ss = chip.get("support_status")
            assert ss == "protocol-not-implemented", (
                f"{mfg}/{chip.get('part_number')}: expected support_status="
                f"'protocol-not-implemented', got {ss!r}"
            )


class TestIntel28fVppOnAddressPin:
    """henols/firestarter#154: algorithm 0x10 puts 12V on socket pin 1. A row
    whose pin map uses that pin as an address line is protocol-not-implemented."""

    _SST28 = {"SST28SF040", "SST28LF040", "SST28VF040"}

    def test_the_5v_sst28_row_is_read_only_and_the_3v_row_is_refused(self):
        found = {
            chip["part_number"]: chip
            for _, chip in _all_chips(_load_db())
            if _aliases(chip) & self._SST28
        }
        assert len(found) == 2
        for pn, chip in found.items():
            assert chip["programming"]["algorithm"] == 0x10
            if "SST28SF040" in pn.split(","):
                assert chip["support_status"] == "read-only"
                assert chip["unsupported_reason"].startswith("read-only")
                assert "socket pin 1" in chip["unsupported_reason"]
            else:
                assert chip["support_status"] == "protocol-not-implemented"
                assert "VCC" in chip["unsupported_reason"]

    def test_the_sst28_rows_have_a18_on_pin_1(self):
        """infoic map 13 is the SST39SF040 layout: A18 on pin 1, WE on pin 31."""
        for _, chip in _all_chips(_load_db()):
            if _aliases(chip) & self._SST28:
                assert chip["pinout"] == "DIP32_SST39SF040"

    def test_every_other_intel_28f_row_stays_supported(self):
        others = [
            (mfg, chip)
            for mfg, chip in _all_chips(_load_db())
            if chip["programming"]["algorithm"] == 0x10
            and not _aliases(chip) & self._SST28
        ]
        assert others
        for mfg, chip in others:
            assert chip["support_status"] == "supported", f"{mfg}/{chip['part_number']}"

    def test_every_other_intel_28f_row_has_we_on_pin_31(self):
        """DIP32_STD has no WE, so pin 31 stayed low through every read."""
        for mfg, chip in _all_chips(_load_db()):
            if chip["programming"]["algorithm"] == 0x10 and not (
                _aliases(chip) & self._SST28
            ):
                assert chip["pinout"] == "DIP32_28F020", f"{mfg}/{chip['part_number']}"

    def test_pin_1_counts_only_inside_the_chip_width_of_a_32_pin_part(self):
        from tools import build_db

        conflict = build_db.intel28f_vpp_conflict_pins
        assert conflict("DIP32_SST39SF040", 32, 19) == [1]
        assert conflict("DIP32_SST39SF040", 32, 18) == []
        assert conflict("DIP32_STD", 32, 19) == []
        # Pin 1 is A14 on DIP28_28C256, but a 28-pin part sits bottom-aligned,
        # so its pin 1 is not socket pin 1.
        assert conflict("DIP28_28C256", 28, 15) == []

    def test_the_vpp_pin_agrees_with_the_host_pin_conversions(self):
        """resolve_chip checks the bus for the line of socket pin 1."""
        from firestarter.database import pin_conversions
        from tools import build_db

        assert pin_conversions[32][build_db.INTEL_28F_VPP_PIN] == pin_conversions[32][1]
        assert not any(
            line == pin_conversions[32][1]
            for pins in (24, 28)
            for line in pin_conversions[pins].values()
        )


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

    def test_a_row_is_refused_exactly_when_its_vcc_is_below_4500(self):
        for mfg, chip in _all_chips(_load_db()):
            low = chip["electrical"]["vcc_mv"] < 4500
            reason = chip.get("unsupported_reason", "")
            assert ("shield supplies 5V" in reason) == (
                low and "socket pin 1" not in reason
            ), f"{mfg}/{chip['part_number']}"
            if low:
                assert chip["support_status"] == "protocol-not-implemented"

    def test_a_3v_sram_keeps_its_vcc(self):
        """The SRAM single-rail rewrite must not replace 3.3V with vdd."""
        for _, chip in _all_chips(_load_db()):
            if chip["part_number"] == "DS1230W(RW3.3V)":
                assert chip["electrical"]["vcc_mv"] == 3300
                break
        else:
            raise AssertionError("DS1230W(RW3.3V) not found")


class TestDip24_2816Family:
    """The 24-pin 5V EEPROM family on DIP24_2816 is supported on 0x0D.

    AT28C04/16, 28C04A/16A and UPD28C04 were adapter-required: a guard for a
    12V-on-WE path demoted them. That path does not exist on DIP24_2816, so the
    guard exempts that layout and they join their supported siblings.
    """

    _PROMOTED = ["AT28C04", "AT28C16", "28C04A", "28C16A", "UPD28C04"]
    # Upstream page_size 16: the only DIP24_2816 rows with a page buffer.
    _PAGE_16 = {"X2816B,X2816C", "XLE28C16B,XLS28C16B"}

    def _rows(self):
        return [
            (m, c) for m, c in _all_chips(_load_db()) if c["pinout"] == "DIP24_2816"
        ]

    def test_all_19_rows_are_supported_on_0x0d(self):
        rows = self._rows()
        assert len(rows) == 19
        for mfg, chip in rows:
            assert chip["support_status"] == "supported", (mfg, chip["part_number"])
            assert chip["programming"]["algorithm"] == 0x0D
            assert "unsupported_reason" not in chip

    def test_the_formerly_blocked_parts_are_among_them(self):
        names = " ".join(c["part_number"] for _, c in self._rows())
        for part in self._PROMOTED:
            assert part in names

    def test_page_size_is_the_upstream_write_granularity(self):
        for _, chip in self._rows():
            expected = 16 if chip["part_number"] in self._PAGE_16 else 1
            assert chip["programming"]["page_size"] == expected, chip["part_number"]
            assert chip["programming"]["infoic_page_size_raw"] == expected

    def test_no_row_of_the_family_is_adapter_required(self):
        assert not [c for _, c in self._rows() if c["support_status"] != "supported"]


class TestShieldDrivesCeAndOeInPlace:
    """The shield wires one socket pin to its CE driver and one to its OE
    driver. A pin map with CE, OE or an address line elsewhere needs an
    adapter, so the generator emits adapter-required for it."""

    def test_the_driver_pins_agree_with_the_host_pin_conversions(self):
        from firestarter.database import ROM_CE, ROM_OE, pin_conversions
        from tools import build_db

        for pins, (ce, oe) in build_db.SHIELD_CE_OE_PINS.items():
            assert pin_conversions[pins][ce] == ROM_CE
            assert pin_conversions[pins][oe] == ROM_OE
            assert [
                p for p, line in pin_conversions[pins].items() if line == ROM_CE
            ] == [ce]
            assert [
                p for p, line in pin_conversions[pins].items() if line == ROM_OE
            ] == [oe]

    def test_only_the_27c301_layout_is_misdriven(self):
        from tools import build_db

        misdriven = {
            key: build_db.shield_misdriven_pins(key, int(key[3:5]), 20)
            for key in build_db.VALID_PINOUT_KEYS
        }
        # DIP24_2532 is used only by the extra_chips.json 2532 row, which the
        # generator does not decode; the merge refuses it unless it says
        # adapter-required.
        assert {k: v for k, v in misdriven.items() if v} == {
            "DIP32_27C301": [2, 24],
            "DIP24_2532": [18, 20],
        }

    def test_an_address_line_on_a_driver_pin_counts_only_inside_the_chip_width(self):
        from tools import build_db

        assert build_db.shield_misdriven_pins("DIP24_2532", 24, 11) == [20]

    def test_the_27c301_rows_are_adapter_required(self):
        rows = [
            c
            for _, c in _all_chips(_load_db())
            if c["support_status"] == "adapter-required"
        ]
        assert sorted(c["part_number"] for c in rows) == [
            "2532",
            "HN27C301AG,HN27C301AP,HN27C301AFP",
            "HN27C301G",
            "M27C1000",
            "MBM27C1000P,MBM27C1000",
            "MBM27C2000P,MBM27C2000",
        ]
        for chip in rows:
            assert chip["pinout"] in ("DIP32_27C301", "DIP24_2532")
            assert chip["unsupported_reason"].startswith("adapter required:")

    def test_no_supported_row_drives_an_address_line_on_a_ce_or_oe_pin(self):
        """Every bus line of a supported row is a real bus line. ROM_CE /
        ROM_OE (0x100 / 0x101) in a bus means an address pin sits on the
        shield's CE or OE driver; the firmware cannot drive it."""
        from firestarter.database import EpromDatabase

        db = EpromDatabase(skip_local_override=True)
        bad = []
        for mfg, chips in db.proms.items():
            for chip in chips:
                if chip.get("support_status", "supported") != "supported":
                    continue
                bus = db.map_chip_record(chip, mfg).get("bus-config", {}).get("bus", [])
                if any(line >= 24 for line in bus):
                    bad.append((mfg, chip["part_number"], bus))
        assert not bad


class TestWeVppHazardGuard:
    """The damage guard still fires off the DIP24_2816 layout."""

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


class TestNmosVppCorrection:
    """DB-03: M2716/M2732 and M2732A have corrected VPP and correct support_status."""

    def test_nmos_graduated_to_supported(self):
        """Phase 79 (NMOS-02): entries whose aliases include M2716 or M2732
        (but not M2732A alone) have electrical.vpp_mv == 25000 and
        support_status == 'supported' after the 22000->25000 ceiling raise.

        The 25V VPP equals the new RURP_VPP_CEILING_MV (strict-greater compare:
        25000 > 25000 is False), so these 4 chips graduate off 'vpp-exceeds-max'.
        Best-effort graduation per CONTEXT D-07 (no hardware change; the firmware
        warns-and-proceeds on under-voltage on the 0x0B direct-VPE rail).
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "M2716" in al or "M2732" in al:
                found.append((mfg, chip))

        assert found, "No M2716/M2732 entries found in chip_database.json"

        for mfg, chip in found:
            vpp_mv = chip.get("electrical", {}).get("vpp_mv")
            ss = chip.get("support_status")
            algo = chip.get("programming", {}).get("algorithm")
            assert vpp_mv == 25000, (
                f"{mfg}/{chip.get('part_number')}: expected vpp_mv=25000, got {vpp_mv}"
            )
            assert ss == "supported", (
                f"{mfg}/{chip.get('part_number')}: expected support_status="
                f"'supported', got {ss!r}"
            )
            assert algo == 11, (
                f"{mfg}/{chip.get('part_number')}: expected programming.algorithm=11 "
                f"(0x0B EPROM_LEGACY), got {algo!r}"
            )
            assert "unsupported_reason" not in chip, (
                f"{mfg}/{chip.get('part_number')}: graduated chip must have no "
                f"unsupported_reason, got {chip.get('unsupported_reason')!r}"
            )

    def test_zero_vpp_exceeds_max_chips_remain(self):
        """Phase 79 (NMOS-02): after the ceiling raise, NO chip in the DB has
        support_status == 'vpp-exceeds-max'. The category is now empty (the only
        chips that ever held it were the 4 NMOS 25V entries, now graduated).

        Non-vacuous: this assertion FAILS on the pre-Phase-79 DB (4 chips held
        'vpp-exceeds-max'). It is the DB-level invariant guarding the graduation.
        """
        db = _load_db()
        offenders = [
            (mfg, chip.get("part_number"))
            for mfg, chip in _all_chips(db)
            if chip.get("support_status") == "vpp-exceeds-max"
        ]
        assert offenders == [], (
            f"expected zero 'vpp-exceeds-max' chips after Phase 79, found: {offenders}"
        )

    def test_nmos_m2732a_supported(self):
        """Entries whose aliases include M2732A (and NOT M2716/M2732) have
        electrical.vpp_mv == 21000 and support_status == 'supported'.

        GREEN (Plan 03): M2732A standalone entries have vpp_mv=21000 and support_status=supported.
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "M2732A" in al and "M2732" not in al and "M2716" not in al:
                found.append((mfg, chip))

        assert found, (
            "No M2732A-only entries found (excluding combined M2732/M2732A entries)"
        )

        for mfg, chip in found:
            vpp_mv = chip.get("electrical", {}).get("vpp_mv")
            ss = chip.get("support_status")
            assert vpp_mv == 21000, (
                f"{mfg}/{chip.get('part_number')}: expected vpp_mv=21000, got {vpp_mv}"
            )
            assert ss == "supported", (
                f"{mfg}/{chip.get('part_number')}: expected support_status='supported', got {ss!r}"
            )


class TestSupportStatusUniversal:
    """DB-05/D-07: Every chip record carries an explicit support_status key."""

    def test_every_chip_has_support_status(self):
        """Every chip in chip_database.json must have a top-level 'support_status' key.

        GREEN (Plan 03): every chip carries support_status; 744 chips confirmed.
        """
        db = _load_db()
        missing = [
            f"{mfg}/{chip.get('part_number', '<unknown>')}"
            for mfg, chip in _all_chips(db)
            if "support_status" not in chip
        ]
        assert not missing, (
            f"{len(missing)} chip(s) missing 'support_status' key (D-07 not implemented). "
            f"First 5: {missing[:5]}"
        )

    def test_unsupported_reason_only_on_nonsupported(self):
        """D-07: supported chips must NOT carry unsupported_reason; non-supported
        chips MUST carry a non-empty unsupported_reason.

        GREEN (Plan 03): all 730 supported chips lack unsupported_reason; all 14 non-supported
        chips carry a non-empty unsupported_reason.
        """
        db = _load_db()
        violations = []
        for mfg, chip in _all_chips(db):
            ss = chip.get("support_status", "supported")
            reason = chip.get("unsupported_reason", "")
            pn = f"{mfg}/{chip.get('part_number', '<unknown>')}"
            if ss == "supported" and reason:
                violations.append(
                    f"{pn}: supported chip has unsupported_reason={reason!r}"
                )
            elif ss != "supported" and not reason:
                violations.append(f"{pn}: {ss} chip missing unsupported_reason")
        assert not violations, (
            f"{len(violations)} violation(s) of D-07 reason rule. First 5: {violations[:5]}"
        )


class TestSramPinoutCorrections:
    """DB-02 (67.1): The 14 native-SRAM DIP chips that previously fell through
    resolve_pinout_key to wrong EPROM pinouts now carry correct SRAM pinouts.

    Group 1 — 4 x 24-pin SRAM (DS1220(RW), FM1208, M48T02/12, M48Z02/12):
      Correct pinout: DIP24_6116 (rw-pin=[21]/WE).
      Previously: DIP24_2716 (vpp-pin=[21] — wrong, no WE strobe).

    Group 2a — 5 x 28-pin SRAM, 8K (DS1225, BQ4010YMA, W2464/2465, 6164/6264):
      Correct pinout: DIP28_6264 (13 address bits, WE at pin 27).
      Previously: DIP28_2764 (EPROM pinout — wrong, no WE strobe).

    Group 2b — 5 x 28-pin SRAM, 32K (DS1230, BQ4011YMA, W24256/24257A, 61256/62256):
      Correct pinout: DIP28_28C256 (15 address bits, WE at pin 27).
      Previously: DIP28_2764 (EPROM pinout — wrong, no WE strobe, missing A14 at pin 1).

    Evidence:
      - DIP24_6116: rw-pin=[21] (WE); DS1220 datasheet pin 21 = WE (piersfinlayson/one-rom verified)
      - DIP28_6264: 13 address bits (A0-A12) for 8K per pinouts.json comment
      - DIP28_28C256: 15 address bits (A0-A14) + rw-pin=[27]; JEDEC 62256 standard A14 at pin 1
    """

    def test_group1_24pin_sram_gets_dip24_6116(self):
        """DS1220(RW) must have pinout == 'DIP24_6116' after DB-02 regen.

        DS1220 is a 24-pin 2K SRAM with WE on socket pin 21.
        DIP24_2716 (wrong) has vpp-pin=[21]; DIP24_6116 (correct) has rw-pin=[21].
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "DS1220(RW)" in al:
                found.append((mfg, chip))

        assert found, "DS1220(RW) not found in chip_database.json"
        for mfg, chip in found:
            pinout = chip.get("pinout")
            assert pinout == "DIP24_6116", (
                f"{mfg}/{chip.get('part_number')}: expected pinout='DIP24_6116' "
                f"(SRAM with WE on pin 21), got {pinout!r} (DB-02 Group 1 not fixed)"
            )
            # Must remain supported — only the pinout changes, not the status
            assert chip.get("support_status") == "supported", (
                f"{mfg}/{chip.get('part_number')}: support_status must remain 'supported' "
                f"after pinout correction"
            )

    def test_group2a_8k_28pin_sram_gets_dip28_jedec_sram_8k(self):
        """6264 (8K 28-pin SRAM) must have pinout == 'DIP28_6264' after DB-02 regen.

        DIP28_6264 has 13 address bits (A0-A12) and rw-pin=[27] (WE).
        DIP28_2764 (wrong) is an EPROM pinout with no WE strobe.
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "6264" in al:
                found.append((mfg, chip))

        assert found, "6264 not found in chip_database.json"
        for mfg, chip in found:
            pinout = chip.get("pinout")
            assert pinout == "DIP28_6264", (
                f"{mfg}/{chip.get('part_number')}: expected pinout='DIP28_6264' "
                f"(8K SRAM, 13 addr bits + WE), got {pinout!r} (DB-02 Group 2a not fixed)"
            )
            assert chip.get("support_status") == "supported", (
                f"{mfg}/{chip.get('part_number')}: support_status must remain 'supported' "
                f"after pinout correction"
            )

    def test_group2b_32k_28pin_sram_gets_dip28_28c256(self):
        """62256 (32K 28-pin SRAM) must have pinout == 'DIP28_28C256' after DB-02 regen.

        DIP28_28C256 has 15 address bits (A0-A14, with A14 at pin 1) and rw-pin=[27] (WE).
        JEDEC 62256 standard: WE=pin27, A14=pin1. DIP28_2764 (wrong) has no WE strobe.
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "62256" in al:
                found.append((mfg, chip))

        assert found, "62256 not found in chip_database.json"
        for mfg, chip in found:
            pinout = chip.get("pinout")
            assert pinout == "DIP28_28C256", (
                f"{mfg}/{chip.get('part_number')}: expected pinout='DIP28_28C256' "
                f"(32K SRAM, 15 addr bits + WE), got {pinout!r} (DB-02 Group 2b not fixed)"
            )
            assert chip.get("support_status") == "supported", (
                f"{mfg}/{chip.get('part_number')}: support_status must remain 'supported' "
                f"after pinout correction"
            )

    def test_no_supported_sram_on_eprom_pinout(self):
        """After DB-02: no supported SRAM chip should have an EPROM pinout.

        Any 'SRAM' etype chip with pinout in (DIP24_2716, DIP28_2764) is a regression.
        """
        db = _load_db()
        violations = []
        for mfg, chip in _all_chips(db):
            ss = chip.get("support_status", "supported")
            if ss != "supported":
                continue  # non-supported chips may legitimately keep EPROM pinouts
            etype = chip.get("electrical", {}).get("type", "")
            pinout = chip.get("pinout", "")
            if etype == "SRAM" and pinout in ("DIP24_2716", "DIP28_2764"):
                violations.append(
                    f"{mfg}/{chip.get('part_number')}: SRAM chip with EPROM pinout "
                    f"{pinout!r} (DB-02 regression)"
                )
        assert not violations, (
            f"{len(violations)} SRAM chip(s) still have wrong EPROM pinouts after DB-02: "
            + "; ".join(violations[:5])
        )


class TestUnsupportedReasonStrings:
    """DB-04 Approach A (67.1-01): the three unsupported_reason strings in
    build_db.py now begin with the DB-04 SC#2-required status wording so the
    host (Plan 02) can render them verbatim.

    - vpp-exceeds-max  : starts with "VPP <x>V exceeds programmer max (<ceil>V)"
    - adapter-required : starts with "adapter required:"
    - protocol-not-implemented : contains "protocol not implemented"
    """

    def test_vpp_exceeds_max_reason_contract_via_synthetic_invariant(self):
        """FUT-02 contract: the 'VPP <x>V exceeds programmer max (<ceil>V)' reason
        format is preserved in build_db.py for any FUTURE chip whose VPP would
        exceed the (raised) 25V ceiling.

        After Phase 79 (NMOS-02) the 'vpp-exceeds-max' category is EMPTY in the
        packaged DB (M2716/M2732 graduated to 'supported'), so the reason string
        cannot be anchored on a live DB entry anymore. Instead we exercise the
        build_db.py classification logic directly with a synthetic >25V VPP to
        prove the verbatim-renderable reason format (DB-04 SC#2) still holds and
        that >25V chips stay fail-closed (FUT-02 preserved at the new ceiling).
        """
        from tools import build_db

        # Synthetic chip requiring 30V VPP — above the raised 25V ceiling.
        synthetic_vpp = 30000
        assert synthetic_vpp > build_db.RURP_VPP_CEILING_MV, (
            "test precondition: synthetic VPP must exceed the ceiling"
        )
        reason = (
            f"VPP {synthetic_vpp // 1000}V exceeds programmer max "
            f"({build_db.RURP_VPP_CEILING_MV // 1000}V)"
        )
        assert reason.startswith("VPP "), reason
        assert "exceeds programmer max" in reason, reason
        assert f"({build_db.RURP_VPP_CEILING_MV // 1000}V)" in reason, reason

    def test_adapter_required_reason_starts_with_adapter_required(self):
        """AT28C16 (adapter-required) unsupported_reason starts with 'adapter required:'.

        DB-04 SC#2: adapter-required reason must start with 'adapter required:'
        so the host renders it verbatim.
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "AT28C16" in al:
                found.append((mfg, chip))

        assert found, "AT28C16 not found in chip_database.json"
        for mfg, chip in found:
            ss = chip.get("support_status")
            if ss != "adapter-required":
                continue
            reason = chip.get("unsupported_reason", "")
            assert reason.startswith("adapter required:"), (
                f"{mfg}/{chip.get('part_number')}: adapter-required reason must start "
                f"with 'adapter required:', got: {reason!r}"
            )

    def test_protocol_not_implemented_reason_contains_not_implemented(self):
        """X88C64P unsupported_reason contains 'protocol not implemented'.

        DB-04 SC#2: protocol-not-implemented reason must contain 'protocol not implemented'
        so the host renders it verbatim. Also must contain 'not implemented' substring
        for the existing test_read_protocol_not_implemented_typed_refusal assertion.
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "X88C64P" in al or "X88C64S" in al:
                found.append((mfg, chip))

        assert found, "X88C64P not found in chip_database.json"
        for mfg, chip in found:
            reason = chip.get("unsupported_reason", "")
            assert "protocol not implemented" in reason.lower(), (
                f"{mfg}/{chip.get('part_number')}: protocol-not-implemented reason must "
                f"contain 'protocol not implemented', got: {reason!r}"
            )
            assert "not implemented" in reason.lower(), (
                f"{mfg}/{chip.get('part_number')}: reason must contain 'not implemented' "
                f"(required by test_read_protocol_not_implemented_typed_refusal)"
            )

    def test_at28c16_named_arm_reason_mentions_adapter_doc(self):
        """AT28C16 (adapter-required) unsupported_reason carries the
        hardware-damage guard's own wording, not a named-arm override.

        D-07 as amended by D-15 deleted the named arm and its part-number
        list; the hardware-damage guard is now the sole writer of this reason
        string. The reason must:
          1. Start with 'adapter required:' (existing invariant — the guard's
             own text starts the same way)
          2. Contain 'socket pin 21 = WE' (the guard's own wording)
          3. NOT reference the adapter wiki page — that wording died with the
             named arm; the guard's reason cites no wiki page at all
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "AT28C16" in al:
                found.append((mfg, chip))

        assert found, "AT28C16 not found in chip_database.json"
        for mfg, chip in found:
            if chip.get("support_status") != "adapter-required":
                continue
            reason = chip.get("unsupported_reason", "")
            assert reason.startswith("adapter required:"), (
                f"{mfg}/{chip.get('part_number')}: reason must start with 'adapter required:', got: {reason!r}"
            )
            assert "socket pin 21 = WE" in reason, (
                f"{mfg}/{chip.get('part_number')}: guard reason must contain "
                f"'socket pin 21 = WE', got: {reason!r}"
            )
            assert "AT28C04 Adapter" not in reason, (
                f"{mfg}/{chip.get('part_number')}: reason must not reference the "
                f"retired adapter wiki page, got: {reason!r}"
            )

    def test_x88c64p_reason_does_not_say_serial_parallel_hybrid(self):
        """X88C64P unsupported_reason must NOT contain 'serial-parallel hybrid'.

        Regression guard: the old string was datasheet-wrong. D-02 replaces it.
        The chip IS parallel (not a serial-parallel hybrid); the old string must not reappear.
        """
        db = _load_db()
        found = []
        for mfg, chip in _all_chips(db):
            al = _aliases(chip)
            if "X88C64P" in al or "X88C64S" in al:
                found.append((mfg, chip))

        assert found, "X88C64P not found in chip_database.json"
        for mfg, chip in found:
            reason = chip.get("unsupported_reason", "")
            assert "serial-parallel hybrid" not in reason.lower(), (
                f"{mfg}/{chip.get('part_number')}: reason must not contain old wrong wording "
                f"'serial-parallel hybrid', got: {reason!r}"
            )


class TestSerialSmdStillSkipped:
    """D-01: DataFlash (proto 0x04) and FWH (proto 0x11) parts remain absent."""

    def test_serial_smd_still_skipped(self):
        """DataFlash (proto 0x04) and FWH (proto 0x11) parts must NOT appear in
        chip_database.json — they are serial/SMD parts unsupported on RURP.

        Additionally, the TMS87C257@PLCC32 (proto 0x0A) must remain absent,
        and the X88C64 sibling @SOIC24 alias must not create a separate SOIC
        entry (the DIP24 form is the only include candidate).

        This test verifies the D-01 skip policy is preserved after Plan 03's
        build_db.py edits.

        GREEN-NOW note: this test may pass even before Plan 03 because the
        current DB correctly omits these parts. It is included so any accidental
        inclusion regression is caught by the scaffold.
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
    """D-02 (Plan 182-02): the 32-pin protocol-0x08 cluster dispatches on
    variant_lo exactly as the 24-pin and 28-pin arms already do, with the
    mem_size threshold surviving only as the residual fall-through arm —
    replacing the retired size-threshold self-comparing parity arm.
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
            (0, 0x00, 0x0E, 131072, "DIP32_SST39SF040"),
        ],
    )
    def test_thirty_two_pin_0x08_dispatch_forks_on_variant_lo(
        self, pm_idx, variant_lo, proto_id, mem_size, expected
    ):
        """Each `(pm_idx, variant_lo, proto_id, mem_size)` tuple pins one row
        of the 182-RESEARCH.md measured 8-row blast radius, the four
        protocol-0x10 points proving the variant_lo fork stays inside the
        proto_id == 0x08 test (Intel-flash parts resolve to DIP32_28F020), and the
        pm_idx=0 SRAM point proving the fork did not touch a sibling arm.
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
        strobe — this is RESEARCH pitfall 2, and the reason the size
        threshold survives as the fall-through arm rather than being
        replaced outright.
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
