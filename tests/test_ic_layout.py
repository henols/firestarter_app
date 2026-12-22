"""Phase 69 / SC#1 + SC#3 regression coverage for ``EpromSpecBuilder``
(ic_layout.py list-vs-int crash fix).

The pre-existing ``vpp-pin <= pin_count`` TypeError was caused by
``_generate_pin_names_for_display`` comparing raw list-valued pin fields (e.g.
``[22]``) against ``pin_count`` (int) without extracting the scalar first.
Phase 69 Plan 01 fixes all three pin fields (rw-pin / vpp-pin / oe-pin) at
every comparison and index site, mirroring the ``database.get_bus_config``
inline pattern.

This file pins the fixed behaviour so the crash class cannot reappear:
- Parametrized tests over representative chips covering shared vpp/oe, distinct
  vpp/oe, rw-pin, and vpp-exceeds-max variants.
- A direct ``build_specifications`` happy-path test for W27C512.
"""

import pytest

from firestarter.constants import FLAG_CAN_ERASE
from firestarter.database import EpromDatabase
from firestarter.ic_layout import EpromSpecBuilder

from .plan_corpus import REAL_DB


@pytest.fixture(scope="module")
def db() -> EpromDatabase:
    return REAL_DB


@pytest.fixture(scope="module")
def spec_builder(db: EpromDatabase) -> EpromSpecBuilder:
    return EpromSpecBuilder(db)


@pytest.mark.parametrize(
    "chip_name",
    [
        "W27C512",  # DIP28, shared vpp/oe-pin=[22] — list-valued shared pin
        "AT28C256",  # DIP28, rw-pin=[27], oe-pin=[22] — rw + oe both lists
        "2732",  # DIP24, vpp-exceeds-max, shared vpp/oe-pin=[20] — list-valued
        "M2716",  # DIP24, vpp-exceeds-max, distinct vpp and oe pins
    ],
)
def test_generate_pin_names_for_display_list_valued_pins_no_crash(
    spec_builder: EpromSpecBuilder,
    db: EpromDatabase,
    chip_name: str,
) -> None:
    """_generate_pin_names_for_display returns a list without raising TypeError
    for chips whose pin-map stores vpp-pin/oe-pin/rw-pin as single-element lists.
    """
    eprom = db.get_eprom(chip_name)
    assert eprom is not None, f"chip {chip_name!r} not found in database"
    result = spec_builder._generate_pin_names_for_display(eprom)
    # Must return a list (not None, not raise).
    assert isinstance(result, list), (
        f"expected list for {chip_name!r}, got {type(result)}"
    )


@pytest.mark.parametrize(
    ("chip_name", "pin_26", "pin_27"),
    [
        ("TMS2764", "NC", "PGM"),  # DIP28_2764
        ("AM27128A", "A13", "PGM"),  # DIP28_27128
        ("AT28C256", "A13", "WE"),  # DIP28_28C256: a real WE
    ],
)
def test_pgm_pin_is_labelled_pgm_and_not_we(
    spec_builder: EpromSpecBuilder,
    db: EpromDatabase,
    chip_name: str,
    pin_26: str,
    pin_27: str,
) -> None:
    eprom = db.get_eprom(chip_name)
    assert eprom is not None
    names = spec_builder._generate_pin_names_for_display(eprom)
    assert names is not None
    assert (names[25], names[26]) == (pin_26, pin_27)


@pytest.mark.parametrize(
    ("chip_name", "pin", "label"),
    [
        ("AM27C010", 30, "NC"),  # infoic map 10 leaves pin 30 unbonded
        ("AM27C020", 30, "A17"),
        ("AT28C010", 30, "NC"),
        ("AT28C010", 31, "WE"),
        ("AT28C040", 1, "A18"),
    ],
)
def test_unbonded_address_pins_are_labelled_nc(
    spec_builder: EpromSpecBuilder,
    db: EpromDatabase,
    chip_name: str,
    pin: int,
    label: str,
) -> None:
    eprom = db.get_eprom(chip_name)
    assert eprom is not None
    names = spec_builder._generate_pin_names_for_display(eprom)
    assert names is not None
    assert names[pin - 1] == label


def test_a_scalar_pgm_pin_override_is_labelled_without_a_crash() -> None:
    db = EpromDatabase(skip_local_override=True)
    spec_builder = EpromSpecBuilder(db)
    eprom = db.get_eprom("TMS2764")
    assert eprom is not None
    db.pin_maps["DIP28_2764"]["pins"] = {
        **db.pin_maps["DIP28_2764"]["pins"],
        "pgm-pin": 27,
    }
    names = spec_builder._generate_pin_names_for_display(eprom)
    assert names is not None
    assert names[26] == "PGM"


def test_build_specifications_happy_path(
    spec_builder: EpromSpecBuilder,
    db: EpromDatabase,
) -> None:
    """build_specifications returns a non-None dict for W27C512 — the full display
    path that was previously un-testable because ic_layout crashed.
    """
    eprom = db.get_eprom("W27C512")
    assert eprom is not None
    result = spec_builder.build_specifications(eprom)
    assert result is not None


# fm-fram-full display-layer companion tests
#
# These tests pin the two display-layer changes that accompany the FM1608
# SRAM→FRAM relabel (operator decision fm-fram-full, 2026-06-25):
#   1. _ELECTRICAL_TYPE_LABEL["FRAM"] == "FRAM"  (resolve_type_label works for FRAM)
#   2. FM1608 build_specifications does NOT include vpp_str (VPP row stays hidden)
#
# Both tests are RED before the ic_layout.py changes (Task 3) and GREEN after.


def test_electrical_type_label_includes_fram(
    spec_builder: EpromSpecBuilder,
) -> None:
    """_ELECTRICAL_TYPE_LABEL must include a 'FRAM' key resolving to 'FRAM' — required
    by the fm-fram-full relabel so the Type column shows 'FRAM' not the protocol fallback
    (D-40 / Pitfall 2: without the key, resolve_type_label falls back to
    get_chip_type_string which would return the protocol-based label, not 'FRAM')."""
    label_map = spec_builder._ELECTRICAL_TYPE_LABEL
    assert "FRAM" in label_map, (
        "_ELECTRICAL_TYPE_LABEL must contain 'FRAM' key (fm-fram-full relabel)"
    )
    assert label_map["FRAM"] == "FRAM", (
        "_ELECTRICAL_TYPE_LABEL['FRAM'] must equal 'FRAM'"
    )


def test_resolve_type_label_fram(
    spec_builder: EpromSpecBuilder,
) -> None:
    """resolve_type_label returns 'FRAM' for electrical_type='FRAM' — the display helper
    must handle the new FRAM value after the fm-fram-full relabel."""
    result = spec_builder.resolve_type_label("FRAM")
    assert result == "FRAM", (
        f"resolve_type_label('FRAM') should return 'FRAM', got {result!r}"
    )


def test_fm1608_vpp_row_hidden_after_relabel(
    spec_builder: EpromSpecBuilder,
    db: EpromDatabase,
) -> None:
    """FM1608 build_specifications must NOT include vpp_str after the SRAM→FRAM relabel.
    FRAM has no programming VPP; the vpp_mv=12000 in the DB is an infoic.xml decode
    artifact.  The VPP-display gate (ic_layout.py build_specifications) must exclude
    FRAM alongside SRAM (gate: electrical-type not in {'SRAM','FRAM'}).
    This is the fm-fram-full Pitfall-2 guard (D-40 / fm-fram-full companion test)."""
    eprom = db.get_eprom("FM1608")
    assert eprom is not None
    # The relabel sets electrical-type = "FRAM" in the mapped data.
    # We call build_specifications with the mapped data which carries
    # electrical-type via _map_data (the 'electrical-type' key).
    result = spec_builder.build_specifications(
        eprom, electrical_type=eprom.get("electrical-type")
    )
    assert result is not None
    assert "vpp_str" not in result, (
        "FM1608 must NOT have a VPP row after SRAM→FRAM relabel; "
        "FRAM has no programming VPP (Pitfall 2 guard / fm-fram-full D-40)"
    )


# HOST protocol-display-name consolidation companion tests


def test_protocol_info_type_matches_chip_type_string_single_source(
    spec_builder: EpromSpecBuilder,
) -> None:
    """_get_protocol_info_structured's `type` field must equal
    get_chip_type_string's fallback label for every protocol id present in
    _PROTOCOL_DISPLAY_NAME — pinning the D-01 single-source invariant so the
    info-line vocabulary and the proto_display fallback vocabulary can never
    re-diverge (IN-01 class guard)."""
    for pid in spec_builder._PROTOCOL_DISPLAY_NAME:
        info = spec_builder._get_protocol_info_structured(pid)
        if info is None:
            continue
        fallback_label = spec_builder.get_chip_type_string(pid)
        assert info["type"] == fallback_label, (
            f"protocol 0x{pid:02X}: _get_protocol_info_structured type "
            f"{info['type']!r} must equal get_chip_type_string fallback "
            f"{fallback_label!r} (D-01 single source)"
        )


def test_protocol_display_name_coverage_reconciled(
    spec_builder: EpromSpecBuilder,
) -> None:
    """0x34 (removed) and 0x11 (FWH) are dropped
    from _get_protocol_info_structured — pinning the D-04 coverage reconcile
    so the host's canonical protocol set cannot silently regress."""
    assert spec_builder._get_protocol_info_structured(0x34) is None
    result_0x11 = spec_builder._get_protocol_info_structured(0x11)
    assert result_0x11 is None, (
        f"0x11 (FWH) must be dropped from protocol_info_data (D-04), got {result_0x11!r}"
    )


# `_interpret_flags` (ic_layout.py ~line 222) reads a THIRD value — the
# upstream database's synthetic `info-flags` bit (0x10, "Electrically
# erasable", set by `_map_data` from the same `electrical.type` check but
# routed through a different code path than `convert_to_programmer`'s
# FLAG_CAN_ERASE). It is already consistent with the other two axes and is
# out of scope for this leg; neither test below reads it.


def test_can_erase_row_and_wire_capability_bit_agree_for_algorithm_13(
    spec_builder: EpromSpecBuilder,
    db: EpromDatabase,
) -> None:
    """AT28C256 (algorithm 13 / 0x0D, electrical-type EEPROM): both axes must
    be affirmative for the SAME chip in the SAME test — the display row via
    ``build_specifications`` and the wire bit via
    ``EpromDatabase.convert_to_programmer`` — because a leg that checks only
    one axis cannot detect a contradiction between them. See the module
    section docstring above for the adopted ERASE-06 reading (D-07:
    "must not contradict", not "must derive from") and why the two axes'
    independence makes agreement here evidence, not a tautology.
    ``_interpret_flags``'s third, unrelated info-flags value is out of scope.
    """
    eprom = db.get_eprom("AT28C256")
    assert eprom is not None, "AT28C256 not found in database"

    display = spec_builder.build_specifications(
        eprom, electrical_type=eprom.get("electrical-type")
    )
    assert display is not None
    assert display.get("can_erase_str", "").startswith("yes"), (
        f"AT28C256 can_erase_str must be affirmative, got "
        f"{display.get('can_erase_str')!r}"
    )

    wire = db.convert_to_programmer(eprom)
    assert wire["flags"] & FLAG_CAN_ERASE, (
        "AT28C256 wire flags must carry FLAG_CAN_ERASE — the two axes must "
        "agree with the affirmative info row above"
    )


def test_can_erase_row_and_wire_capability_bit_agree_for_uv_eprom(
    spec_builder: EpromSpecBuilder,
    db: EpromDatabase,
) -> None:
    """AM27512 (UV-EPROM): the negative control. Both axes must be negative
    for the same chip — the display row states the UV-erase-only outcome and
    the wire bit is clear. Same chip, opposite polarity from the algorithm-13
    leg above — this is what proves that leg measures real agreement rather
    than a constant that would pass for any chip.

    Adopted reading of ERASE-06 (152-CONTEXT.md D-07's decomposition, which
    names the pre-153 state as `info`'s row "contradicts" the wire flag, not
    as `info` failing to derive from it): the requirement is that the two
    axes must not contradict, not that `info` must be computed from the wire
    bit. The two axes are derived from different data, so their continued
    independence — and their agreement here, in both directions — is
    evidence, not a tautology. ``_interpret_flags``'s third, unrelated
    info-flags value is out of scope for this leg.
    """
    eprom = db.get_eprom("AM27512")
    assert eprom is not None, "AM27512 not found in database"

    display = spec_builder.build_specifications(
        eprom, electrical_type=eprom.get("electrical-type")
    )
    assert display is not None
    assert display.get("can_erase_str", "") == "no (UV erase only)", (
        f"AM27512 can_erase_str must state UV-erase-only, got "
        f"{display.get('can_erase_str')!r}"
    )

    wire = db.convert_to_programmer(eprom)
    assert not (wire["flags"] & FLAG_CAN_ERASE), (
        "AM27512 (UV-EPROM) wire flags must NOT carry FLAG_CAN_ERASE — the "
        "two axes must agree with the negative info row above"
    )


def test_the_rev_2_2_jp5_renderer_is_absent_from_the_class(
    spec_builder: EpromSpecBuilder,
) -> None:
    assert not hasattr(spec_builder, "_get_rev2_2_jumper_settings_data"), (
        "_get_rev2_2_jumper_settings_data must be deleted from the class — "
        "it renders a bridged solder jumper as a settable Rev 2.2 config "
        "header"
    )


def test_the_jumper_blocks_are_rev_0_1_rev_2_0_2_1_and_rev_2_2_2_3(
    spec_builder: EpromSpecBuilder,
    db: EpromDatabase,
) -> None:
    """The Rev 2.2 and later block is required now (JMP-03). It shows the three-position JP4 header and
    never a JP5 entry, because JP5 is a bridged solder jumper, not a header."""
    eprom = db.get_eprom("AM27C040")
    assert eprom is not None, "AM27C040 not found in database"

    result = spec_builder.build_specifications(
        eprom, electrical_type=eprom.get("electrical-type")
    )
    assert result is not None

    jumpers = result["jumpers"]
    assert list(jumpers) == ["0 & 1", "2.0 & 2.1", "2.2 and later"]
    assert set(jumpers["2.0 & 2.1"]["jumpers"]) == {"jp4"}
    assert set(jumpers["2.2 and later"]["jumpers"]) == {"jp4"}
    for block in jumpers.values():
        assert "jp5" not in block["jumpers"]
        assert block["drawing"]
        for jumper in block["jumpers"].values():
            assert set(jumper) == {"choices", "selected_label", "instruction"}

    def _no_jp5_or_22(node: object) -> None:
        if isinstance(node, dict):
            assert "2.2" not in node, f"dead '2.2' key found: {jumpers!r}"
            assert "jp5" not in node, f"dead 'jp5' key found: {jumpers!r}"
            for value in node.values():
                _no_jp5_or_22(value)

    _no_jp5_or_22(jumpers)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("62256", "SRAM (volatile)"),
        ("DS1225(RW)", "SRAM (non-volatile)"),
        ("DS1225(TEST)", "SRAM (non-volatile)"),
        ("FM1808", "SRAM (non-volatile)"),
        ("W27C512", "EEPROM"),
    ],
)
def test_info_type_line_tells_sram_retention(
    spec_builder: EpromSpecBuilder,
    db: EpromDatabase,
    name: str,
    expected: str,
) -> None:
    """The info Type line tells a plain SRAM from an NVRAM or FRAM part.
    A chip without electrical.non_volatile keeps its plain type label."""
    eprom = db.get_eprom(name)
    assert eprom is not None
    result = spec_builder.build_specifications(
        eprom, electrical_type=eprom.get("electrical-type")
    )
    assert result is not None
    assert result["type_str"] == expected


# --- The DIP drawing names each pin from the pin map only --------------------------------------


def _expected_names(pins: dict, pin_count: int, nc_pins: list) -> list[str]:
    """Each pin's functions from pinouts.json, written out without the shared helper."""

    def as_list(value):
        return value if isinstance(value, list) else [] if value is None else [value]

    funcs: dict[int, list[str]] = {}
    vcc = as_list(pins.get("vcc-pin"))
    for key, name in (
        ("vcc-pin", "VCC"),
        ("gnd-pin", "GND"),
        ("ce-pin", "CE"),
        ("oe-pin", "OE"),
        ("pgm-pin", "PGM"),
        ("rw-pin", "WE"),
        ("vpp-pin", "VPP"),
    ):
        for p in as_list(pins.get(key)):
            funcs.setdefault(p, []).append(name)
    static_high_names = pins.get("static-high-names", {})
    for p in as_list(pins.get("static-high-pins")):
        if p not in vcc:
            funcs.setdefault(p, []).append(static_high_names.get(str(p), "CE2"))
    for i, p in enumerate(as_list(pins.get("address-bus-pins"))):
        if p not in funcs and p not in nc_pins:
            funcs[p] = [f"A{i}"]
    for i, p in enumerate(as_list(pins.get("data-bus-pins"))):
        funcs.setdefault(p, [f"D{i}"])
    return ["/".join(funcs.get(p, ["NC"])) for p in range(1, pin_count + 1)]


def test_every_chip_drawing_matches_its_pin_map(
    spec_builder: EpromSpecBuilder, db: EpromDatabase
) -> None:
    seen = set()
    for eprom in db.get_eproms():
        pin_map = eprom.get("pin-map")
        nc_pins = eprom.get("nc-pins") or []
        key = (eprom.get("pin-count"), pin_map, tuple(nc_pins))
        if not pin_map or key in seen:
            continue
        seen.add(key)
        pins = db.pin_maps[pin_map]["pins"]
        expected = _expected_names(pins, eprom["pin-count"], nc_pins)
        assert spec_builder._generate_pin_names_for_display(eprom) == expected, key
        adapter = db.get_adapter_table(eprom["pin-count"], pin_map, nc_pins)
        assert [name for _, name in adapter] == expected, key
    assert len({k[1] for k in seen}) == len(db.pin_maps)


@pytest.mark.parametrize(
    ("chip_name", "pin", "label"),
    [
        ("2732", 20, "OE/VPP"),  # DIP24_2732: VPP shares OE
        ("AM27512", 22, "OE/VPP"),  # DIP28_27512
        ("AM27C080", 24, "OE/VPP"),  # DIP32_27C801
        ("AM27C080", 1, "A19"),
        ("2532", 20, "CE"),  # DIP24_2532 has no OE
        ("2532", 18, "A11"),
        ("6264", 26, "CE2"),  # DIP28_6264: static-high pin 26
        ("DS1225(RW)", 26, "NC"),  # DIP28_NVRAM_8K: pin 26 not held high
        ("AT28C256", 27, "WE"),
        ("AT29C256", 1, "WE"),  # DIP28_AT29C256
        ("AT29C256", 27, "A14"),
        ("AT49F002", 1, "RST"),  # DIP32_29F002: static-high pin 1 (/RESET)
        ("P28F001BX-T", 30, "RP"),  # DIP32_28F001BX: static-high pin 30
        ("628128", 30, "CE2"),  # DIP32_SRAM_CS2
        ("628128", 29, "WE"),
        ("628512", 3, "A14"),  # DIP32_SRAM
        ("628512", 31, "A15"),
    ],
)
def test_shared_and_special_pins_are_named_from_the_pin_map(
    spec_builder: EpromSpecBuilder,
    db: EpromDatabase,
    chip_name: str,
    pin: int,
    label: str,
) -> None:
    eprom = db.get_eprom(chip_name)
    assert eprom is not None, chip_name
    names = spec_builder._generate_pin_names_for_display(eprom)
    assert names is not None
    assert names[pin - 1] == label
