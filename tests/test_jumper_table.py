"""Tests for the per-pin-map jumper table (jumper_table.py) and the `info` jumper blocks.

Every test calls production code with shipped data (`pinouts.json`, `chip_database.json`) or with a
synthetic pin map. No test reads source text. No test reads a file outside this repository: the
Rev 0/1 values below were transcribed by hand from `firestarter_fw/document/rurp_schematics_rev1.pdf`.
"""

from __future__ import annotations

from typing import Any

import pytest

from firestarter import jumper_table
from firestarter.database import EpromDatabase
from firestarter.ic_layout import EpromSpecBuilder
from firestarter.jumper_table import (
    JUMPER_TABLE,
    NO_ENTRY_FORMAT,
    REV01_KEY,
    REV20_KEY,
    REV22_KEY,
    VPP_UNREACHABLE_TEXT,
    Jp1,
    Jp2,
    Jp3,
    Jp4Rev20,
    Jp4Rev22,
    Note,
    VppLanding,
    derive_pin1_signal,
    derive_vpp_landing,
)

from .plan_corpus import REAL_DB

ROW_COUNT = 748
PIN_MAP_COUNT = 26


@pytest.fixture(scope="module")
def db() -> EpromDatabase:
    return REAL_DB


@pytest.fixture(scope="module")
def spec_builder(db: EpromDatabase) -> EpromSpecBuilder:
    return EpromSpecBuilder(db)


@pytest.fixture(scope="module")
def rendered(
    db: EpromDatabase, spec_builder: EpromSpecBuilder
) -> list[tuple[str, dict]]:
    """(pin map, build_specifications output) for every row of the shipped database."""
    rows = []
    for manufacturer, ics in db.proms.items():
        for ic in ics:
            mapped = db.map_chip_record(ic, manufacturer)
            spec = spec_builder.build_specifications(
                mapped, electrical_type=mapped.get("electrical-type")
            )
            assert spec is not None
            rows.append((mapped["pin-map"], spec))
    return rows


def _pin_count(pin_map_key: str) -> int:
    return int(pin_map_key.split("_")[0].removeprefix("DIP"))


def _block_text(block: dict[str, Any]) -> list[str]:
    text = list(block["notes"]) + list(block["drawing"])
    for jumper in block["jumpers"].values():
        text.extend(jumper.values())
    return text


# --- JMP-02: every pin map has an entry --------------------------------------------------------


def test_every_shipped_pin_map_has_a_table_entry(db: EpromDatabase) -> None:
    assert len(db.pin_maps) == PIN_MAP_COUNT
    assert set(db.pin_maps) == set(JUMPER_TABLE)


def test_every_entry_renders_all_three_revision_blocks() -> None:
    for key, entry in JUMPER_TABLE.items():
        blocks = jumper_table.render_blocks(entry)
        assert list(blocks) == [REV01_KEY, REV20_KEY, REV22_KEY], key
        assert set(blocks[REV01_KEY]["jumpers"]) == {"jp1", "jp2", "jp3"}, key
        assert set(blocks[REV20_KEY]["jumpers"]) == {"jp4"}, key
        assert set(blocks[REV22_KEY]["jumpers"]) == {"jp4"}, key


# --- JMP-01: the recorded facts agree with pinouts.json ---------------------------------------


def test_recorded_vpp_landing_matches_pinouts(db: EpromDatabase) -> None:
    for key, pin_map in db.pin_maps.items():
        derived = derive_vpp_landing(pin_map["pins"], _pin_count(key))
        assert JUMPER_TABLE[key].vpp_lands is derived, key


def test_recorded_pin1_signal_matches_pinouts(db: EpromDatabase) -> None:
    for key, pin_map in db.pin_maps.items():
        assert JUMPER_TABLE[key].pin1_signal == derive_pin1_signal(pin_map["pins"]), key


@pytest.mark.parametrize(
    ("pins", "pin_count", "expected"),
    [
        ({"oe-pin": [22]}, 28, VppLanding.NONE),
        ({"vpp-pin": [22], "oe-pin": [22]}, 28, VppLanding.OE),
        ({"vpp-pin": [1], "oe-pin": [24]}, 32, VppLanding.SOCKET_1),
        ({"vpp-pin": [1], "oe-pin": [22]}, 28, VppLanding.SOCKET_3),
        ({"vpp-pin": [21], "oe-pin": [20]}, 24, VppLanding.SOCKET_25),
        ({"vpp-pin": [21]}, 24, VppLanding.SOCKET_25),
        # VPP on a pin that reaches a socket pin the table has no class for.
        ({"vpp-pin": [2], "oe-pin": [22]}, 28, None),
        # VPP on the OE line of a different pin map: not a socket bus line.
        ({"vpp-pin": [22], "oe-pin": [20]}, 28, None),
        # VPP on a pin with no shield bus line (GND).
        ({"vpp-pin": [14], "oe-pin": [22]}, 28, None),
        ({"vpp-pin": [1]}, 40, None),
    ],
)
def test_derive_vpp_landing_each_branch(
    pins: dict, pin_count: int, expected: VppLanding | None
) -> None:
    assert derive_vpp_landing(pins, pin_count) is expected


def test_a_pin_map_that_moves_vpp_no_longer_matches_its_entry(
    db: EpromDatabase,
) -> None:
    moved = dict(db.pin_maps["DIP28_2764"]["pins"])
    moved["vpp-pin"] = moved["oe-pin"]
    assert derive_vpp_landing(moved, 28) is not JUMPER_TABLE["DIP28_2764"].vpp_lands


@pytest.mark.parametrize(
    ("pins", "expected"),
    [
        ({"vpp-pin": [1], "address-bus-pins": [10, 9]}, "VPP"),
        ({"nc-pin": [1, 26]}, "NC"),
        ({"static-high-pins": [1], "address-bus-pins": [12, 11]}, "HIGH"),
        ({"rw-pin": [1], "address-bus-pins": [10, 9]}, "WE"),
        ({"address-bus-pins": [12, 11, 1]}, "A2"),
        ({"address-bus-pins": [12, 11]}, "UNASSIGNED"),
        ({}, "UNASSIGNED"),
    ],
)
def test_derive_pin1_signal_each_branch(pins: dict, expected: str) -> None:
    assert derive_pin1_signal(pins) == expected


# --- Fail closed on an unknown pin map (D-E) ------------------------------------------------


def test_lookup_returns_none_for_an_unknown_or_absent_pin_map() -> None:
    assert jumper_table.lookup("DIP28_NOT_IN_TABLE") is None
    assert jumper_table.lookup(None) is None
    assert jumper_table.lookup("") is None


def test_an_unknown_pin_map_shows_no_jumper_setting(
    db: EpromDatabase, spec_builder: EpromSpecBuilder
) -> None:
    eprom = dict(db.get_eprom("AM27C64"))
    eprom["pin-map"] = "DIP28_USER_MAP"
    spec = spec_builder.build_specifications(eprom, electrical_type="UV-EPROM")
    assert spec is not None
    assert spec["jumpers"] == {}
    assert spec["jumper_note"] == NO_ENTRY_FORMAT.format(pin_map="DIP28_USER_MAP")


def test_a_known_pin_map_has_no_fail_closed_note(
    db: EpromDatabase, spec_builder: EpromSpecBuilder
) -> None:
    spec = spec_builder.build_specifications(
        db.get_eprom("AM27C64"), electrical_type="UV-EPROM"
    )
    assert spec is not None
    assert "jumper_note" not in spec
    assert list(spec["jumpers"]) == [REV01_KEY, REV20_KEY, REV22_KEY]


# --- JMP-03 / JMP-04: rendered output for every row ------------------------------------------


def test_every_row_gets_the_three_revision_blocks(
    rendered: list[tuple[str, dict]],
) -> None:
    assert len(rendered) == ROW_COUNT
    for pin_map, spec in rendered:
        assert list(spec["jumpers"]) == [REV01_KEY, REV20_KEY, REV22_KEY], pin_map


def test_no_row_shows_the_two_state_silkscreen_clause_or_jp3_labels_on_jp4(
    rendered: list[tuple[str, dict]],
) -> None:
    for pin_map, spec in rendered:
        for block in spec["jumpers"].values():
            for text in _block_text(block):
                assert "Open for 32 pin" not in text, pin_map
                assert "Closed for 28 pin" not in text, pin_map
        for key in (REV20_KEY, REV22_KEY):
            jp4 = spec["jumpers"][key]["jumpers"]["jp4"]
            for text in jp4.values():
                assert "28pin" not in text, pin_map
                assert "32pin" not in text, pin_map
        rev20 = spec["jumpers"][REV20_KEY]["jumpers"]["jp4"]
        assert rev20["choices"] == '"Only for ROMs with VPP on P1"', pin_map
        rev22 = spec["jumpers"][REV22_KEY]
        assert rev22["jumpers"]["jp4"]["choices"] == jumper_table.JP4_REV22_CHOICES
        assert _silkscreen_line(rev22) is None, pin_map


# --- JMP-05: the known wrong outputs are corrected -------------------------------------------


def test_vpp_on_oe_maps_get_no_jp3_vpp_position_and_no_closed_jp4(
    rendered: list[tuple[str, dict]],
) -> None:
    rows = [s for p, s in rendered if p in ("DIP28_27512", "DIP32_27C801")]
    assert len(rows) == 45 + 8
    for spec in rows:
        rev01 = spec["jumpers"][REV01_KEY]["jumpers"]
        assert rev01["jp3"]["selected_label"] == Jp3.NO_JUMPER.value
        rev20 = spec["jumpers"][REV20_KEY]["jumpers"]
        assert rev20["jp4"]["selected_label"] == Jp4Rev20.OPEN.value


def test_32pin_vpp_on_pin1_maps_get_jp4_open_and_no_jumper(
    rendered: list[tuple[str, dict]],
) -> None:
    rows = [
        s
        for p, s in rendered
        if p
        in (
            "DIP32_STD",
            "DIP32_27C020",
            "DIP32_27C301",
            "DIP32_28F020",
            "DIP32_28F001BX",
        )
    ]
    assert len(rows) == 31 + 83 + 5 + 33 + 4
    for spec in rows:
        rev20 = spec["jumpers"][REV20_KEY]["jumpers"]["jp4"]
        rev22 = spec["jumpers"][REV22_KEY]["jumpers"]["jp4"]
        assert rev20["selected_label"] == Jp4Rev20.OPEN.value
        assert rev22["selected_label"] == Jp4Rev22.NO_JUMPER.value


# --- JMP-06: VPP on socket pin 25 ------------------------------------------------------------


def test_2716_rows_state_vpp_unreachable_before_rev_2_2(
    rendered: list[tuple[str, dict]],
) -> None:
    rows = [s for p, s in rendered if p == "DIP24_2716"]
    assert len(rows) == 15
    for spec in rows:
        assert VPP_UNREACHABLE_TEXT in spec["jumpers"][REV01_KEY]["notes"]
        assert VPP_UNREACHABLE_TEXT in spec["jumpers"][REV20_KEY]["notes"]
        rev22 = spec["jumpers"][REV22_KEY]
        assert VPP_UNREACHABLE_TEXT not in rev22["notes"]
        assert rev22["jumpers"]["jp4"]["selected_label"] == Jp4Rev22.POLE_24.value


def test_only_socket_25_maps_state_vpp_unreachable(
    rendered: list[tuple[str, dict]],
) -> None:
    with_note = {
        p
        for p, s in rendered
        if any(VPP_UNREACHABLE_TEXT in b["notes"] for b in s["jumpers"].values())
    }
    assert with_note == {"DIP24_2716", "DIP24_2532"}


# --- JMP-07: "does not matter" only where the table says so ----------------------------------


def test_does_not_matter_never_appears_on_rev_2_2(
    rendered: list[tuple[str, dict]],
) -> None:
    for pin_map, spec in rendered:
        for text in _block_text(spec["jumpers"][REV22_KEY]):
            assert "does not matter" not in text, pin_map


def test_rev_2_0_does_not_matter_only_on_24pin_rows(
    rendered: list[tuple[str, dict]],
) -> None:
    rows = [
        p
        for p, s in rendered
        if s["jumpers"][REV20_KEY]["jumpers"]["jp4"]["selected_label"]
        == Jp4Rev20.DOES_NOT_MATTER.value
    ]
    assert len(rows) == 15 + 1 + 16 + 19 + 6
    assert {p.split("_")[0] for p in rows} == {"DIP24"}


def test_probe_pending_rows_show_no_note(rendered: list[tuple[str, dict]]) -> None:
    for pin_map, spec in rendered:
        for block in spec["jumpers"].values():
            for note in block["notes"]:
                assert "not measured" not in note, pin_map


def test_drawings_do_not_name_the_poles(rendered: list[tuple[str, dict]]) -> None:
    for pin_map, spec in rendered:
        block = spec["jumpers"][REV22_KEY]
        shown = (
            block["drawing"] + block["notes"] + [block["jumpers"]["jp4"]["instruction"]]
        )
        for text in shown:
            assert "24-pin pole" not in text, pin_map
            assert "28-pin pole" not in text, pin_map


# --- JMP-08: Rev 0/1 matches rurp_schematics_rev1.pdf ----------------------------------------
#
# Transcribed from firestarter_fw/document/rurp_schematics_rev1.pdf (title block "Rev: 0"):
#   JP1 "24pin ROM VCC": common = socket 28; pin 1 = A13 net; pin 3 = +5 V.
#   JP2 ">=SST39SF020 & 28C512 need A17": common = socket 30; pin 1 = +5 V; pin 3 = A17 net.
#   JP3 "W27C010/AT27C010 needs p1 VPE/VPP (32 pin)": common = Q8 collector;
#       pin 1 = socket 3; pin 3 = socket 1.
# A 24-pin chip has VCC at socket 28, and a 28-pin chip has VCC at socket 30.

EXPECTED_REV01 = {
    "DIP24_2716": (Jp1.VCC, Jp2.DOES_NOT_MATTER, Jp3.DOES_NOT_MATTER),
    "DIP24_2532": (Jp1.VCC, Jp2.DOES_NOT_MATTER, Jp3.DOES_NOT_MATTER),
    "DIP24_2732": (Jp1.VCC, Jp2.DOES_NOT_MATTER, Jp3.NO_JUMPER),
    "DIP24_2816": (Jp1.VCC, Jp2.DOES_NOT_MATTER, Jp3.NO_JUMPER),
    "DIP24_6116": (Jp1.VCC, Jp2.DOES_NOT_MATTER, Jp3.NO_JUMPER),
    "DIP28_2764": (Jp1.A13, Jp2.VCC, Jp3.PIN28),
    "DIP28_27128": (Jp1.A13, Jp2.VCC, Jp3.PIN28),
    "DIP28_27011": (Jp1.A13, Jp2.VCC, Jp3.PIN28),
    "DIP28_27256": (Jp1.A13, Jp2.VCC, Jp3.PIN28),
    "DIP28_27512": (Jp1.A13, Jp2.VCC, Jp3.NO_JUMPER),
    "DIP28_28C256": (Jp1.A13, Jp2.VCC, Jp3.NO_JUMPER),
    "DIP28_28C64": (Jp1.A13, Jp2.VCC, Jp3.NO_JUMPER),
    "DIP28_6264": (Jp1.A13, Jp2.VCC, Jp3.NO_JUMPER),
    "DIP28_NVRAM_8K": (Jp1.A13, Jp2.VCC, Jp3.NO_JUMPER),
    "DIP28_AT29C256": (Jp1.A13, Jp2.VCC, Jp3.NO_JUMPER),
    "DIP32_STD": (Jp1.A13, Jp2.A17, Jp3.PIN32),
    "DIP32_27C020": (Jp1.A13, Jp2.A17, Jp3.PIN32),
    "DIP32_27C301": (Jp1.A13, Jp2.A17, Jp3.PIN32),
    "DIP32_28F020": (Jp1.A13, Jp2.A17, Jp3.PIN32),
    "DIP32_28F001BX": (Jp1.A13, Jp2.A17, Jp3.PIN32),
    "DIP32_27C801": (Jp1.A13, Jp2.A17, Jp3.NO_JUMPER),
    "DIP32_SST39SF040": (Jp1.A13, Jp2.A17, Jp3.NO_JUMPER),
    "DIP32_29F002": (Jp1.A13, Jp2.A17, Jp3.NO_JUMPER),
    "DIP32_SRAM": (Jp1.A13, Jp2.A17, Jp3.NO_JUMPER),
    "DIP32_SRAM_CS2": (Jp1.A13, Jp2.A17, Jp3.NO_JUMPER),
    "DIP32_28C040": (Jp1.A13, Jp2.A17, Jp3.NO_JUMPER),
}


def test_rev01_values_match_the_rev1_schematic() -> None:
    assert set(EXPECTED_REV01) == set(JUMPER_TABLE)
    for key, (jp1, jp2, jp3) in EXPECTED_REV01.items():
        entry = JUMPER_TABLE[key]
        assert (entry.jp1, entry.jp2, entry.jp3) == (jp1, jp2, jp3), key


def test_jp3_selects_a_vpp_position_only_where_vpp_is_on_chip_pin_1() -> None:
    for key, entry in JUMPER_TABLE.items():
        if entry.jp3 is Jp3.PIN28:
            assert entry.vpp_lands is VppLanding.SOCKET_3, key
        elif entry.jp3 is Jp3.PIN32:
            assert entry.vpp_lands is VppLanding.SOCKET_1, key
        else:
            assert entry.vpp_lands not in (VppLanding.SOCKET_1, VppLanding.SOCKET_3), (
                key
            )


def test_jp5_note_only_where_pin_1_carries_a19() -> None:
    notes = {k: jumper_table.notes_for(e) for k, e in JUMPER_TABLE.items()}
    with_note = {
        k for k, n in notes.items() if jumper_table.Note.JP5_A19 in n[REV20_KEY]
    }
    assert with_note == {k for k, e in JUMPER_TABLE.items() if e.pin1_signal == "A19"}
    assert with_note == {
        k for k, n in notes.items() if jumper_table.Note.JP5_A19 in n[REV22_KEY]
    }
    for n in notes.values():
        assert jumper_table.Note.JP5_A19 not in n[REV01_KEY]


def test_notes_come_from_the_pin_map_facts_not_the_key() -> None:
    """Two entries with the same facts get the same notes, whatever their pin-map key."""
    from dataclasses import replace

    template = JUMPER_TABLE["DIP28_27256"]
    cases = {
        (VppLanding.SOCKET_25, "A7"): ((Note.VPP_UNREACHABLE,),) * 2 + ((),),
        (VppLanding.OE, "A19"): ((), (Note.JP5_A19,), (Note.JP5_A19,)),
        (VppLanding.OE, "A20"): ((), (Note.JP5_A19,), (Note.JP5_A19,)),
        (VppLanding.NONE, "A18"): ((), (), ()),
        (VppLanding.SOCKET_1, "VPP"): ((), (), ()),
    }
    for (lands, pin1), expected in cases.items():
        entry = replace(template, vpp_lands=lands, pin1_signal=pin1)
        notes = jumper_table.notes_for(entry)
        assert (notes[REV01_KEY], notes[REV20_KEY], notes[REV22_KEY]) == expected


# --- The drawings show the pins, and a jumper only where one is needed ---------------------------

BRIDGE_ACROSS = "══"
BRIDGE_DOWN = "║"


def _count(lines: list[str], glyph: str) -> int:
    return sum(line.count(glyph) for line in lines)


def test_rev01_drawing_bridges_exactly_the_jumpers_the_chip_needs() -> None:
    for key, entry in JUMPER_TABLE.items():
        drawing = jumper_table.render_blocks(entry)[REV01_KEY]["drawing"]
        needed = (
            1  # JP1 always selects 5V or A13
            + (entry.jp2 is not Jp2.DOES_NOT_MATTER)
            + (entry.jp3 in (Jp3.PIN28, Jp3.PIN32))
        )
        assert _count(drawing, BRIDGE_DOWN) == needed, key
        assert _count(drawing, BRIDGE_ACROSS) == 0, key


@pytest.mark.parametrize(
    ("jp3", "bridged_row"),
    [(Jp3.PIN32, 2), (Jp3.PIN28, 4)],
)
def test_rev01_jp3_bridge_goes_to_d_for_32pin_and_c_for_28pin(
    jp3: Jp3, bridged_row: int
) -> None:
    entry = JUMPER_TABLE["DIP32_STD" if jp3 is Jp3.PIN32 else "DIP28_2764"]
    drawing = jumper_table.render_blocks(entry)[REV01_KEY]["drawing"]
    jp3_column = drawing[0].index("JP3") + 1
    assert drawing[bridged_row][jp3_column] == BRIDGE_DOWN
    other_row = 4 if bridged_row == 2 else 2
    assert (
        len(drawing[other_row]) <= jp3_column or drawing[other_row][jp3_column] == " "
    )


def test_rev20_drawing_bridges_only_when_closed() -> None:
    for key, entry in JUMPER_TABLE.items():
        drawing = jumper_table.render_blocks(entry)[REV20_KEY]["drawing"]
        closed = entry.rev20_jp4 is Jp4Rev20.CLOSED
        assert (_count(drawing, BRIDGE_ACROSS) == 1) is closed, key
        assert _count(drawing, BRIDGE_DOWN) == 0, key


def test_rev22_drawing_bridges_only_the_selected_pole() -> None:
    for key, entry in JUMPER_TABLE.items():
        drawing = jumper_table.render_blocks(entry)[REV22_KEY]["drawing"]
        assert _count(drawing, BRIDGE_ACROSS) == (
            entry.rev22_jp4 is Jp4Rev22.POLE_28
        ), key
        assert _count(drawing, BRIDGE_DOWN) == (entry.rev22_jp4 is Jp4Rev22.POLE_24), (
            key
        )


def test_drawings_show_the_silkscreen_pin_names_and_have_no_trailing_space() -> None:
    blocks = jumper_table.render_blocks(JUMPER_TABLE["DIP32_STD"])
    rev01 = "\n".join(blocks[REV01_KEY]["drawing"])
    for name in ("JP1", "JP2", "JP3", "5V", "A17", "A13", "VPP"):
        assert name in rev01
    for block in blocks.values():
        assert _silkscreen_line(block) in (
            None,
            jumper_table.JP4_SILKSCREEN_LINE,
        )
        for line in block["drawing"]:
            assert line == line.rstrip()


def _silkscreen_line(block: dict[str, Any]) -> str | None:
    lines = [ln.strip() for ln in block["drawing"] if "silkscreen" in ln]
    return lines[0] if lines else None
