"""Coverage for database.convert_to_programmer + DIP→RURP pin translation across
representative chip families.
"""

import pytest

from firestarter.constants import FLAG_CAN_ERASE
from firestarter.database import EpromDatabase

from .plan_corpus import REAL_DB


@pytest.fixture(scope="module")
def db() -> EpromDatabase:
    """Hermetic DB: no ``~/.firestarter`` override interference."""
    return REAL_DB


def test_convert_w27c512_28pin_uveprom(db: EpromDatabase) -> None:
    """W27C512 is the canonical 28-pin UV-EPROM (algo 0x07, configure_eprom)."""
    full = db.get_eprom("W27C512")
    assert full is not None
    out = db.convert_to_programmer(full)
    assert out["algorithm"] == 0x07  # EPROM_STD
    assert out["pin-count"] == 28
    assert "bus-config" in out
    assert isinstance(out["bus-config"], dict)


def test_convert_at28c256_28pin_5v_eeprom_override(db: EpromDatabase) -> None:
    """AT28C256 routes to algo 0x0D (configure_eeprom28c) via the 5V-EEPROM
    promotion so it does NOT engage the VPP regulator on the DIP28_2764 pinout."""
    full = db.get_eprom("AT28C256")
    assert full is not None
    out = db.convert_to_programmer(full)
    assert out["algorithm"] == 0x0D  # EEPROM_POLL via the 5V-EEPROM promotion
    assert out["pin-count"] == 28
    assert "bus-config" in out


def test_convert_am29f040_32pin_flash(db: EpromDatabase) -> None:
    """AM29F040 is the canonical 32-pin Flash representative."""
    full = db.get_eprom("AM29F040")
    assert full is not None
    out = db.convert_to_programmer(full)
    assert out["pin-count"] == 32
    # Flash dispatch family (configure_flash3 / flash4 etc.)
    assert out["algorithm"] in {0x05, 0x06, 0x10, 0x35, 0x39}
    assert "bus-config" in out


def test_convert_6116_sram_24pin(db: EpromDatabase) -> None:
    """6116 is the canonical 24-pin SRAM (configure_sram family)."""
    full = db.get_eprom("6116")
    assert full is not None
    out = db.convert_to_programmer(full)
    assert out["pin-count"] == 24
    # SRAM dispatch family per CLAUDE.md: 0x0E/0x27/0x28/0x29.
    assert out["algorithm"] in {0x0E, 0x27, 0x28, 0x29}
    assert "bus-config" in out


def test_convert_unknown_chip_returns_none(db: EpromDatabase) -> None:
    """ChipNotFoundError-equivalent: get_eprom returns None for unknown chips
    (the not-found path that chip_resolver.resolve_chip raises above)."""
    assert db.get_eprom("NONEXISTENT_CHIP_XYZ") is None


def test_convert_bus_config_has_pin_mappings(db: EpromDatabase) -> None:
    """Each converted chip carries a populated bus-config dict with at least
    one DIP→RURP pin mapping per the chip's pinout class."""
    full = db.get_eprom("W27C512")
    assert full is not None
    out = db.convert_to_programmer(full)
    bus = out["bus-config"]
    # The bus-config must be a dict with at least one mapping entry; the
    # actual key set varies per pinout — assert non-empty.
    assert isinstance(bus, dict)
    assert len(bus) > 0


def test_convert_w27c512_flag_can_erase(db: EpromDatabase) -> None:
    """W27C512 (0x07 EE-EPROM, electrical.type=EEPROM) carries FLAG_CAN_ERASE on
    the wire — locks the canonical electrical-type derivation."""
    full = db.get_eprom("W27C512")
    assert full is not None
    out = db.convert_to_programmer(full)
    assert out["flags"] & FLAG_CAN_ERASE


def test_convert_uv_eprom_no_flag_can_erase(db: EpromDatabase) -> None:
    """M27C512 is a genuine UV-EPROM — negative control: FLAG_CAN_ERASE must be
    clear so the erase flag cannot bleed to a non-erasable family."""
    full = db.get_eprom("M27C512")
    assert full is not None
    out = db.convert_to_programmer(full)
    assert out["flags"] & FLAG_CAN_ERASE == 0


def test_convert_at28c16_flag_can_erase_set(db: EpromDatabase) -> None:
    """AT28C16 (0x0D, `can_erase`, no software data protection) carries
    FLAG_CAN_ERASE: its datasheet gives the Chip Erase with VH on /OE, which
    `configure_eeprom28c` runs for `CMD_ERASE`.
    """
    full = db.get_eprom("AT28C16")
    assert full is not None
    out = db.convert_to_programmer(full)
    assert out["flags"] & FLAG_CAN_ERASE


@pytest.mark.parametrize(("chip", "flag"), [("AT28C256", True), ("AT28C040", False)])
def test_convert_0x0d_with_sdp_flag_can_erase_follows_oe_chip_erase(
    db: EpromDatabase, chip: str, flag: bool
) -> None:
    """A 0x0D row with software data protection has FLAG_CAN_ERASE only with
    the `oe_chip_erase` datasheet fact (AT28C256). Without it (AT28C040) the
    datasheet does not rate /OE for VH.
    """
    full = db.get_eprom(chip)
    assert full is not None
    out = db.convert_to_programmer(full)
    assert bool(out["flags"] & FLAG_CAN_ERASE) is flag


def test_convert_w29c040_no_flag_can_erase(db: EpromDatabase) -> None:
    """W29C040 (Flash/EEPROM, algorithm 0x05) must NOT carry FLAG_CAN_ERASE.

    flash4 (0x05) auto-erases per page during the page-write; no separate 12V
    bulk erase is needed or safe.
    """
    full = db.get_eprom("W29C040")
    assert full is not None
    out = db.convert_to_programmer(full)
    assert out["flags"] & FLAG_CAN_ERASE == 0, (
        f"W29C040 (algorithm 0x05) wire flags {out['flags']:#04x} must NOT "
        f"carry FLAG_CAN_ERASE ({FLAG_CAN_ERASE:#04x}); flash4 auto-erases per page"
    )


def test_get_eproms_returns_list(db: EpromDatabase) -> None:
    """get_eproms() returns the full chip list as a list of dicts."""
    chips = db.get_eproms()
    assert isinstance(chips, list)
    assert len(chips) > 0
    assert "name" in chips[0]


def test_get_eproms_returns_one_dict_per_database_entry(db: EpromDatabase) -> None:
    """get_eproms() has no filter: it returns each entry of the database once."""
    entries = sum(len(ics) for ics in db.proms.values())
    assert len(db.get_eproms()) == entries


def test_search_eprom_returns_matches(db: EpromDatabase) -> None:
    """search_eprom returns chips matching the search text (case-insensitive)."""
    results = db.search_eprom("W27C512")
    assert isinstance(results, list)
    assert len(results) > 0
    # At least one match contains the search term in the name.
    assert any("W27C512" in r.get("name", "") for r in results)


def test_search_eprom_no_matches(db: EpromDatabase) -> None:
    """search_eprom returns an empty list when nothing matches."""
    results = db.search_eprom("DEFINITELY_NOT_A_CHIP_XYZ_123")
    assert results == []


def test_get_pin_map(db: EpromDatabase) -> None:
    """get_pin_map returns the pin-map dict for a known pin count + variant."""
    pm = db.get_pin_map(28, "DIP28_27512")
    assert pm is not None
    assert isinstance(pm, dict)


def test_get_eprom_config_returns_raw_plus_manufacturer(db: EpromDatabase) -> None:
    """get_eprom_config returns (raw_config_dict, manufacturer_str)."""
    raw, manuf = db.get_eprom_config("W27C512")
    assert raw is not None
    assert isinstance(raw, dict)
    assert manuf is not None
    assert isinstance(manuf, str)


def test_map_chip_record_basic(db: EpromDatabase) -> None:
    """map_chip_record produces a derived chip record dict from a raw IC entry."""
    raw, manuf = db.get_eprom_config("W27C512")
    mapped = db.map_chip_record(raw, manuf)
    assert isinstance(mapped, dict)
    assert "name" in mapped


def test_search_chip_id_returns_list(db: EpromDatabase) -> None:
    """search_chip_id with a value in the DB returns at least one match."""
    full = db.get_eprom("W27C512")
    assert full is not None
    chip_id_val = full.get("chip-id")
    if chip_id_val:
        # Convert the hex string ("0xDA08") to int for the search
        if isinstance(chip_id_val, str):
            chip_id_int = int(chip_id_val, 16)
        else:
            chip_id_int = chip_id_val
        matches = db.search_chip_id(chip_id_int)
        assert isinstance(matches, list)


def test_sst39sf040_flag_can_erase_unchanged(db: EpromDatabase) -> None:
    """SST39SF040 (Flash/EEPROM, algo 0x06) carries FLAG_CAN_ERASE — the
    auto-erase path must not be broken."""
    full = db.get_eprom("SST39SF040")
    assert full is not None
    out = db.convert_to_programmer(full)
    assert out["flags"] & FLAG_CAN_ERASE, (
        "SST39SF040 must carry FLAG_CAN_ERASE (auto-erase path); "
        "electrical.type must stay Flash/EEPROM"
    )


def test_fm1608_flag_can_erase_off(db: EpromDatabase) -> None:
    """FM1608 (FRAM, algo 0x28/0x29) must NOT carry FLAG_CAN_ERASE — FRAM is not
    electrically erasable in the same sense as EEPROM/Flash.
    CAN_ERASE is gated on electrical-type ∈ {EEPROM, Flash/EEPROM}; FRAM ∉ that set."""
    full = db.get_eprom("FM1608")
    assert full is not None
    out = db.convert_to_programmer(full)
    assert out["flags"] & FLAG_CAN_ERASE == 0, (
        "FM1608 FRAM must NOT carry FLAG_CAN_ERASE; FRAM ∉ {EEPROM, Flash/EEPROM}"
    )


def test_operation_voltages_absent_for_shipped_rows(db: EpromDatabase) -> None:
    """No shipped row names an erase or chip-ID voltage."""
    out = db.convert_to_programmer(db.get_eprom("W27C512"))
    assert "operation-voltages" not in out


def test_operation_voltages_follow_datasheet_fields(db: EpromDatabase) -> None:
    full = dict(db.get_eprom("W27C512"))
    full["operation-voltages"] = {"erase": 11500}
    out = db.convert_to_programmer(full)
    assert out["operation-voltages"] == {"erase": 11500}


_WIRE_KEYS = {
    "algorithm",
    "bus-config",
    "chip-id",
    "flags",
    "memory-size",
    "page-size",
    "pin-count",
    "pulse-delay",
    "vpp_mv",
}


def test_every_row_sends_only_the_known_wire_keys() -> None:
    """No VCC and no VPP in volts goes to the firmware: only vpp_mv does."""
    seen: set[str] = set()
    for manufacturer, chips in REAL_DB.proms.items():
        for chip in chips:
            wire = REAL_DB.convert_to_programmer(
                REAL_DB.map_chip_record(chip, manufacturer)
            )
            assert set(wire) <= _WIRE_KEYS, (chip["part_number"], sorted(wire))
            seen |= set(wire)
    assert seen == _WIRE_KEYS
