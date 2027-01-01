"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson
Permission is hereby granted under MIT license.

EPROM and pin-map database: loads the base JSON plus user overrides, merges
them, answers queries, and translates a generic EPROM pinout into the RURP's
hardware-specific bus configuration.

`EpromDatabase` is a singleton -- it initialises once and later instantiations
return the same instance.
"""

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

from firestarter import eprom_rows
from firestarter.config import get_local_database, get_local_pin_maps
from firestarter.constants import (
    FLAG_BOOT_BLOCK_LOCKOUT,
    FLAG_CAN_ERASE,
    FLAG_MARGIN_MODE,
    FLAG_UNLOCK_555,
    MARGIN_MODE_RAIL_MV,
    UNLOCK_555_ADDRESSES,
)
from firestarter.erase_support import erase_accepted

ROM_CE = 0x100
ROM_OE = 0x101
# pin_conversions: RURP board-wiring layer.
# Maps DIP socket pin number → RURP bus line number (hardware-specific).
# This is DISTINCT from pinouts.json (loaded as self.pin_maps), which maps
# chip pin function → DIP socket pin number (chip-specific).
# They COMPOSE in get_bus_config(): pinouts.json gives function→socket-pin,
# pin_conversions gives socket-pin→bus-line. There is ONE source of truth
# per layer, not duplication.
pin_conversions = {
    # Maps EPROM pin number to RURP hardware line number
    24: {
        1: 7,
        2: 6,
        3: 5,
        4: 4,
        5: 3,
        6: 2,
        7: 1,
        8: 0,
        18: ROM_CE,
        19: 10,
        20: ROM_OE,
        21: 11,
        22: 9,
        23: 8,
        # Pin 24 (VCC) sits at DIP32 socket position 28 = bus line 13 on the RURP
        # shield. Bus line 13 must be driven HIGH to supply VCC to the DIP24 chip.
        24: 13,
    },
    28: {
        1: 15,
        2: 12,
        3: 7,
        4: 6,
        5: 5,
        6: 4,
        7: 3,
        8: 2,
        9: 1,
        10: 0,
        20: ROM_CE,
        21: 10,
        22: ROM_OE,
        23: 11,
        24: 9,
        25: 8,
        26: 13,
        27: 14,
    },
    32: {
        1: 21,
        2: 16,
        3: 15,
        4: 12,
        5: 7,
        6: 6,
        7: 5,
        8: 4,
        9: 3,
        10: 2,
        11: 1,
        12: 0,
        22: ROM_CE,
        23: 10,
        24: ROM_OE,
        26: 9,
        27: 8,
        25: 11,
        28: 13,
        29: 14,
        30: 20,
        31: 22,
    },
}

logger = logging.getLogger("Database")


def format_mv(mv: int) -> str:
    """Render a millivolt integer as the project's one human-facing voltage string.

    This is the single definition of the millivolt-to-human render used by every
    display call site (`ic_layout.py`'s `vcc_str`/`vpp_str` and `eprom_info.py`'s
    `vpp_str`). The format is one decimal and a lowercase `v`
    (`f"{mv / 1000:.1f}v"`). It takes an `int` because `_map_data` enforces
    the numeric convention.
    """
    return f"{mv / 1000:.1f}v"


def _read_config_file(filename: str) -> dict:
    """
    Reads a JSON configuration file from the 'data' subdirectory.
    Helper function for use within this module.
    """
    path = Path(os.path.dirname(__file__))
    filepath = path / "data" / filename
    try:
        with filepath.open("rt") as file:
            config = json.load(file)
        return config
    except FileNotFoundError:
        logger.error(f"Configuration file not found: {filepath}")
        return {}
    except json.JSONDecodeError:
        logger.error(f"Error decoding JSON from file: {filepath}")
        return {}


def strip_mode(name: str) -> str:
    """'DS1245AB(RW)' -> 'ds1245ab': the name without its mode annotation."""
    return re.sub(r"\([^)]*\)", "", name).strip().lower()


def chip_address_width(memory_size: int):
    """Address lines a chip of `memory_size` bytes needs, or None when unknown."""
    return (memory_size - 1).bit_length() if memory_size > 1 else None


# Pin-map keys whose chips (all or some) use other keys:
# {old key: (new keys, warning for a local override of the old key)}.
_MOVED_PIN_MAPS = {
    "DIP28_2764": (
        ("DIP28_27128", "DIP28_27011"),
        "Your pin-map override for DIP28_2764 applies only to 2764/27C64 "
        "chips. 27128/27C128 chips use DIP28_27128 and 27011 chips use "
        "DIP28_27011.",
    ),
    "DIP32_27C020": (
        ("DIP32_27C301",),
        "Your pin-map override for DIP32_27C020 does not apply to "
        "27C301/27C1000 chips (OE on pin 2, A16 on pin 24). They use DIP32_27C301.",
    ),
    "DIP32_28C512_EEPROM": (
        ("DIP32_28C040",),
        "Your pin-map override for DIP32_28C512_EEPROM is not used. "
        "28C512/28C010/28C020/28C040 chips use DIP32_28C040.",
    ),
    "DIP28_JEDEC_SRAM_8K": (
        ("DIP28_6264", "DIP28_NVRAM_8K"),
        "Your pin-map override for DIP28_JEDEC_SRAM_8K is not used. 8K SRAM and "
        "FRAM chips use DIP28_6264 or DIP28_NVRAM_8K.",
    ),
    "DIP28_6264": (
        ("DIP28_NVRAM_8K",),
        "Your pin-map override for DIP28_6264 does not apply to the 8K NVRAM "
        "and FRAM chips (DS1225, BQ4010, FM1608, FM16W08, M48T59). They use "
        "DIP28_NVRAM_8K, which does not hold pin 26 high.",
    ),
    "DIP28_28C256": (
        ("DIP28_AT29C256",),
        "Your pin-map override for DIP28_28C256 does not apply to AT29C256 and "
        "AT29LV256 (WE on pin 1, A14 on pin 27). They use DIP28_AT29C256.",
    ),
    "DIP32_SST39SF040": (
        ("DIP32_29F002", "DIP32_SRAM", "DIP32_SRAM_CS2", "DIP32_NVRAM_128K"),
        "Your pin-map override for DIP32_SST39SF040 does not apply to the flash "
        "chips with RESET on pin 1 (DIP32_29F002) or to 32-pin SRAM, which has WE "
        "on pin 29 (DIP32_SRAM, DIP32_SRAM_CS2, DIP32_NVRAM_128K).",
    ),
    "DIP32_SRAM_CS2": (
        ("DIP32_NVRAM_128K",),
        "Your pin-map override for DIP32_SRAM_CS2 does not apply to the 128K "
        "NVRAM chips (DS1245, BQ4013, M48T128, M48T129, M48Z128, M48Z129). They "
        "use DIP32_NVRAM_128K, which does not hold pin 30 high.",
    ),
    "DIP32_28F020": (
        ("DIP32_28F001BX",),
        "Your pin-map override for DIP32_28F020 does not apply to 28F001BX and "
        "CAT28F001P chips (RP# on pin 30). They use DIP32_28F001BX.",
    ),
}


class EpromDatabase:
    """
    Manages the EPROM and pin map database for the Firestarter application.
    It loads, merges, and provides access to EPROM definitions and pin map
    configurations. Each call to EpromDatabase() returns a fresh instance;
    pass skip_local_override=True to skip loading ~/.firestarter/database.json
    and ~/.firestarter/pinmaps.json (useful in tests for deterministic results).
    """

    def __init__(self, skip_local_override: bool = False):
        self.proms: dict[str, Any] = {}
        self.pin_maps: dict[str, Any] = {}
        self._ambiguous: dict[str, list[tuple[dict, str]]] | None = None
        self._initialize_database_core(skip_local_override=skip_local_override)
        logger.debug("EpromDatabase initialized.")

    def _initialize_database_core(self, skip_local_override: bool = False):
        """
        Loads and merges EPROM and pin map data.
        When skip_local_override=True, only the packaged chip_database.json and
        pinouts.json are loaded; ~/.firestarter user overrides are skipped.
        """
        self.proms = _read_config_file("chip_database.json")

        if not skip_local_override:
            # Load and merge local user EPROM database (~/.firestarter/database.json).
            # Per-user corrections live there — the shipped chip_database.json is
            # generated from upstream infoic.xml via tools/build_db.py and should
            # not be hand-edited.
            local_db = get_local_database()
            if local_db:
                self.proms = self._merge_databases(self.proms, local_db)

        # Load base pin maps
        self.pin_maps = _read_config_file("pinouts.json")

        if not skip_local_override:
            # Load and merge local user pin maps
            local_pin_maps = get_local_pin_maps()
            if local_pin_maps:
                self.pin_maps = self._merge_pin_maps(self.pin_maps, local_pin_maps)

    def _merge_databases(self, db: dict, manual_db: dict) -> dict:
        """
        Merges two EPROM database dictionaries. `manual_db` takes precedence.
        Modifies and returns the `db` dictionary.
        """
        for key, manual_items in manual_db.items():
            if key in db:
                # An override row names the shipped row it replaces with the
                # shipped part_number string. It can carry that string in
                # `part_number`, the key that `info -c` exports, or in `name`,
                # the key that the wiki documents. Both keys work.
                existing = {item["part_number"]: item for item in db[key]}
                for manual_item in manual_items:
                    target = manual_item.get("part_number")
                    if target not in existing:
                        target = manual_item.get("name")
                    if target in existing:
                        # Top-level keys of the override replace the shipped ones.
                        existing[target].update(manual_item)
                    else:
                        db[key].append(manual_item)
            else:
                # Add entirely new key
                db[key] = manual_items
        return db

    def _merge_pin_maps(self, pin_maps_base: dict, manual_pin_map: dict) -> dict:
        """
        Merges two pin map configuration dictionaries. `manual_pin_map` takes precedence.
        Modifies and returns the `pin_maps_base` dictionary.
        """
        for key, sub_map in manual_pin_map.items():
            if key not in pin_maps_base:
                # Add new top-level key entirely if it doesn't exist
                pin_maps_base[key] = sub_map
            else:
                # Replace sub-objects in the existing key
                for sub_key, sub_value in sub_map.items():
                    pin_maps_base[key][sub_key] = (
                        sub_value  # Replace existing or add new
                    )
        for old_key, (new_keys, message) in _MOVED_PIN_MAPS.items():
            if old_key in manual_pin_map and not set(new_keys) & manual_pin_map.keys():
                logger.warning(message)
        return pin_maps_base

    def get_pin_map(self, pins: int | None, pin_map_id: str | None):
        """
        Retrieves a specific pin map configuration.
        """
        if pin_map_id in self.pin_maps:
            return self.pin_maps[pin_map_id].get("pins")
        return None

    def get_bus_config(self, pins: int, variant: str, address_width=None):
        """
        Generates the RURP-specific bus configuration from a generic pin map.

        `address_width` is the chip's own address width, from its infoic size.
        The bus keeps only that many lines (A0 first), so a smaller chip on a
        wider pin map never drives the pins above its top address line.
        """
        # The variant is the pinout key, e.g., "DIP28_27512"
        pin_map_data = self.get_pin_map(pins, variant)
        if not pin_map_data:
            return None

        map_config = {}
        bus = []
        if "address-bus-pins" in pin_map_data and pins in pin_conversions:
            for pin in pin_map_data["address-bus-pins"][:address_width]:
                if pin in pin_conversions[pins]:
                    bus.append(pin_conversions[pins][pin])
                else:
                    logger.warning(
                        f"Pin {pin} not in pin_conversions for {pins}-pin EPROM during bus config."
                    )
            map_config["bus"] = bus
        else:
            logger.warning(
                f"Missing 'address-bus-pins' or pin_conversions for {pins}-pin EPROM."
            )
            return None  # Cannot form bus without address pins

        # A UV EPROM's PGM pin is its rw line: the firmware holds it high for
        # read and low for write. A map with its own rw-pin keeps that pin.
        rw_source = "rw-pin" if "rw-pin" in pin_map_data else "pgm-pin"

        # Handle pins that can be a single value or a list
        for pin_func, source in [("rw-pin", rw_source), ("vpp-pin", "vpp-pin")]:
            if source in pin_map_data:
                pin_val = pin_map_data[source]
                # The value can be a list (e.g., [22]) or a single int.
                # We'll take the first element if it's a list.
                pin_to_check = pin_val[0] if isinstance(pin_val, list) else pin_val

                if pin_to_check in pin_conversions.get(pins, {}):
                    resolved = pin_conversions[pins][pin_to_check]
                    if pin_func == "vpp-pin" and resolved in (ROM_CE, ROM_OE):
                        continue  # No dedicated VPP pin; firmware defaults vpp_line=0xFF (VPE path)
                    map_config[pin_func] = resolved
                else:
                    logger.warning(
                        f"Pin function '{source}' with pin number {pin_to_check} not in pin_conversions for {pins}-pin EPROM."
                    )

        static_high_pins = list(pin_map_data.get("static-high-pins", []))
        if pins == 24:
            # A 24-pin chip's VCC pin is socket pin 28, bus line 13. On Rev 2.x
            # the socket pin gets +5 V only while line 13 is high (Q11 drives
            # Q12); while it is low, R27 pulls the pin to 0 V. On Rev 0/1, JP1
            # gives the pin +5 V and line 13 has no effect. So every 24-pin map
            # holds its VCC line high.
            vcc = pin_map_data.get("vcc-pin", [])
            for pin in vcc if isinstance(vcc, list) else [vcc]:
                if pin not in static_high_pins:
                    static_high_pins.append(pin)
        if static_high_pins and pins in pin_conversions:
            static_high = []
            for pin in static_high_pins:
                if pin in pin_conversions[pins]:
                    static_high.append(pin_conversions[pins][pin])
                else:
                    logger.warning(
                        f"static-high-pin {pin} not in pin_conversions for {pins}-pin EPROM."
                    )
            if static_high:
                map_config["static-high"] = static_high

        return map_config

    def get_pin_signals(
        self, pin_count: int, pinout_key: str, nc_pins=()
    ) -> list[str] | None:
        """Return the signal name of each DIP pin 1..pin_count, from pinouts.json only.

        This is the one source of the pin names. The `info` DIP drawing uses it.
        Returns None if the pinout key is unknown.

        - A pin with two functions gets both names, for example "OE/VPP".
        - A static-high pin that is not VCC gets its name from the map's
          `static-high-names` (for example "RST" or "RP"). With no name it is an
          active-high chip enable: "CE2".
        - An address pin in `nc_pins` (unbonded on this chip) and a pin with no
          function are "NC".
        """
        pin_map_data = self.get_pin_map(pin_count, pinout_key)
        if not pin_map_data:
            return None

        pin_signals: dict[int, str] = {}

        def _pins(value) -> list:
            if isinstance(value, list):
                return value
            return [] if value is None else [value]

        def _assign(pins_val, signal):
            for p in _pins(pins_val):
                if p in pin_signals and signal not in pin_signals[p].split("/"):
                    pin_signals[p] = pin_signals[p] + "/" + signal
                else:
                    pin_signals[p] = signal

        vcc_pins = _pins(pin_map_data.get("vcc-pin"))
        _assign(vcc_pins, "VCC")
        _assign(pin_map_data.get("gnd-pin"), "GND")
        _assign(pin_map_data.get("ce-pin"), "CE")
        _assign(pin_map_data.get("oe-pin"), "OE")
        _assign(pin_map_data.get("pgm-pin"), "PGM")
        _assign(pin_map_data.get("rw-pin"), "WE")
        _assign(pin_map_data.get("vpp-pin"), "VPP")  # "OE/VPP" when shared
        static_high_names = pin_map_data.get("static-high-names", {})
        for p in _pins(pin_map_data.get("static-high-pins")):
            if p not in vcc_pins:
                _assign(p, static_high_names.get(str(p), "CE2"))

        for i, p in enumerate(_pins(pin_map_data.get("address-bus-pins"))):
            if p not in pin_signals and p not in nc_pins:
                pin_signals[p] = f"A{i}"

        for i, p in enumerate(_pins(pin_map_data.get("data-bus-pins"))):
            if p not in pin_signals:
                pin_signals[p] = f"D{i}"

        return [pin_signals.get(p, "NC") for p in range(1, pin_count + 1)]

    def map_chip_record(self, ic: dict, manufacturer: str) -> dict:
        """Public alias for `_map_data` — stable surface for callers outside this module.

        It keeps the (ic, manufacturer) -> dict contract when `_map_data`
        changes.
        """
        return self._map_data(ic, manufacturer)

    def _map_data(self, ic: dict, manufacturer: str) -> dict:
        """
        Transforms raw EPROM data from the JSON structure into a more processed
        and usable dictionary format for the application.

        This includes converting string hex values to integers, determining EPROM type,
        extracting voltages, and attaching the RURP-specific bus configuration.
        """
        electrical = ic.get("electrical", {})
        programming = ic.get("programming", {})
        pin_count = electrical.get("pin_count")
        pinout_key = ic.get("pinout")

        # Read algorithm integer directly — set by build_db.py from upstream protocol_id
        protocol_id = programming.get("algorithm", 0)

        # The DB doesn't have the raw flags, so we infer what we can
        info_flags = 0
        if programming.get("chip_id_check"):
            info_flags |= 0x00000020  # Has Readable Chip ID
        if electrical.get("type") in ("EEPROM", "Flash/EEPROM"):
            info_flags |= 0x00000010  # Can be electrically erased

        # Carry the raw electrical.type string through so the
        # list/search view (print_eprom_list_table) can reach the same ground-truth
        # field that the info view (build_specifications) uses, via the shared
        # resolve_type_label helper.  Key "electrical-type" consumed by eprom_info.py.
        # Direct indexing, never `.get(key, 0)` — a
        # `~/.firestarter/database.json` override missing `vcc_mv` or
        # `pulse_duration_us` must raise `KeyError` loudly here, not
        # silently resolve to `0`. `pulse-delay: 0` means
        # "algorithm-controlled", so a silently-defaulted `0` would program a
        # 0x07 chip with no pulse at all. `vpp_mv` is different: a chip with
        # no VPP has no `vpp_mv`, and 0 is what the wire sends for it.
        data = {
            "name": ic.get("part_number"),
            "manufacturer": manufacturer,
            "memory-size": electrical.get("size_bytes", 0),
            "pin-count": pin_count,
            "vpp_mv": electrical.get("vpp_mv", 0),
            "vcc_mv": electrical["vcc_mv"],
            "pulse-delay": programming["pulse_duration_us"],
            "info-flags": info_flags,
            "flags": 0,
            "protocol-id": protocol_id,
            "pin-map": pinout_key,
            "nc-pins": ic.get("nc_pins", []),
            "electrical-type": electrical.get("type", ""),
            # infoic flags bit 15 (MP_PROTECT_AFTER): the chip has software
            # data protection, so the SDP sequences are commands to it.
            "protect-on-after": bool(programming.get("protect_on_after")),
            # infoic flags bit 14 (MP_OFF_PROTECT_BEFORE).
            "protect-off-before": bool(programming.get("protect_off_before")),
            # infoic flags bit 0x10: the catalog lists an erase for the chip.
            "can-erase": bool(programming.get("can_erase")),
        }

        # SRAM-class rows only. info shows it on the Type line.
        if "non_volatile" in electrical:
            data["non-volatile"] = electrical["non_volatile"]

        # Per-operation voltages, only where a datasheet-backed row gives one.
        # The firmware's DAC regulation needs them for erase and chip-ID.
        # No shipped row has them.
        operation_voltages = {
            op: int(electrical[key])
            for op, key in (("erase", "erase_mv"), ("chip-id", "chip_id_mv"))
            if electrical.get(key)
        }
        if operation_voltages:
            data["operation-voltages"] = operation_voltages

        chip_id_val = programming.get("chip_id_value")
        if chip_id_val:
            data["chip-id"] = int(chip_id_val, 16)

        # Carry per-chip page_size when present. Set by
        # build_db.py for a chip whose OWN upstream protocol_id is 0x0D.
        # This guard is a TRUTHINESS
        # test (`if page_size_val:`), not a presence test -- a page_size of
        # 0 is therefore silently dropped and unreachable on the wire from
        # this host. Chips absent from both sources omit the field and
        # ride the firmware's own named AT28C page-size floor constant.
        # The internal dict key is page_size (underscore); the WIRE
        # key is page-size (hyphen, KEY_PAGE_SIZE in command_frame.py) --
        # deliberately distinct spellings for the same English word.
        page_size_val = programming.get("page_size")
        if page_size_val:
            data["page_size"] = int(page_size_val)

        unlock_addresses = programming.get("unlock_addresses")
        if unlock_addresses:
            data["unlock-addresses"] = [int(a) for a in unlock_addresses]

        if programming.get("boot_block_lockout"):
            data["boot-block-lockout"] = True

        # The rail of a MARGIN MODE write is on A9 (VID) and on VPP, so its
        # target is the one value in both ranges, not the datasheet VPP.
        if programming.get("margin_mode"):
            data["margin-mode"] = True
            data["vpp_mv"] = MARGIN_MODE_RAIL_MV

        fast_algorithm = programming.get("fast_algorithm")
        if fast_algorithm:
            data["fast-algorithm"] = fast_algorithm

        if pin_count and pinout_key:
            bus_config = self.get_bus_config(
                pin_count, pinout_key, chip_address_width(data["memory-size"])
            )
            if bus_config:
                data["bus-config"] = bus_config
        return data

    def get_eproms(self) -> list:
        """Return every EPROM in the database, one mapped dict for each entry."""
        return [
            self._map_data(ic_config, manufacturer)
            for manufacturer, ics in self.proms.items()
            for ic_config in ics
        ]

    def find_chip_configs(self, chip_name: str) -> list[tuple[dict, str]]:
        """Return every database row `chip_name` selects, as
        (config_dict, manufacturer) pairs in database order.

        A name matches a row's `part_number` directly, or one of its
        comma-separated aliases. Upstream infoic.xml encodes chip aliases as
        comma-separated lists (e.g. "AT28C256,AT28C256E,AT28HC256"), which
        build_db.py preserves in the part_number field.

        infoic.xml also annotates many names with a parenthetical mode, such
        as "(RW)", "(TEST)" or "(RW3.3V)" (e.g. "DS1245AB(RW),DS1245Y(RW)"). A
        name matches an annotated alias with the annotation stripped, but only
        when no row matches the name as typed: "DS1220(TEST)" selects the
        (TEST) row, never the (RW) row that "DS1220" also matches.

        The same part number can name rows of different manufacturers, which
        program differently. `PART@MANUFACTURER` selects one manufacturer's
        rows; see `resolve_manufacturer` for how the manufacturer matches.
        """
        name, at, wanted = chip_name.partition("@")
        manufacturer_wanted = self.resolve_manufacturer(wanted) if at else None
        if at and manufacturer_wanted is None:
            return []
        query = name.strip().lower()
        query_stripped = strip_mode(name)
        exact: list[tuple[dict, str]] = []
        stripped: list[tuple[dict, str]] = []
        for manufacturer, ics in self.proms.items():
            if manufacturer_wanted is not None and manufacturer != manufacturer_wanted:
                continue
            for ic_config in ics:
                part_number = ic_config.get("part_number", "")
                aliases = part_number.split(",")
                if query == part_number.lower() or query in (
                    a.strip().lower() for a in aliases
                ):
                    exact.append((ic_config, manufacturer))
                elif query_stripped and query_stripped in (
                    strip_mode(a) for a in aliases
                ):
                    stripped.append((ic_config, manufacturer))
        return exact or stripped

    def get_eprom_config(self, chip_name: str):
        """
        Retrieves the raw configuration data for a specific EPROM by its name.
            Returns (config_dict, manufacturer_str) or (None, None).

        The first row `find_chip_configs` selects; see there for how a name
        matches.
        """
        matches = self.find_chip_configs(chip_name)
        return matches[0] if matches else (None, None)

    def resolve_manufacturer(self, wanted: str) -> str | None:
        """The manufacturer `wanted` names: an exact name, ignoring case, else
        the one manufacturer it is a prefix of. None when it names none, or is
        a prefix of more than one."""
        wanted = wanted.strip().lower()
        if not wanted:
            return None
        names = list(self.proms)
        exact = [m for m in names if m.lower() == wanted]
        if exact:
            return exact[0]
        prefixed = [m for m in names if m.lower().startswith(wanted)]
        return prefixed[0] if len(prefixed) == 1 else None

    def qualified_chip_name(
        self, chip_name: str, ic_config: dict, manufacturer: str
    ) -> str:
        """The name that selects this one row: the row's alias that `chip_name`
        matched, with its mode annotation, then `@` and the manufacturer.

        The manufacturer is its first word when that word names it alone, so
        the name needs no shell quoting ('27C128@MICROCHIP', not
        '27C128@MICROCHIP memory').
        """
        name = chip_name.partition("@")[0].strip()
        aliases = [a.strip() for a in ic_config.get("part_number", "").split(",")]
        alias = next(
            (a for a in aliases if a.lower() == name.lower()),
            next(
                (a for a in aliases if strip_mode(a) == strip_mode(name)),
                aliases[0],
            ),
        )
        first_word = manufacturer.split()[0] if manufacturer.split() else manufacturer
        short = (
            first_word
            if self.resolve_manufacturer(first_word) == manufacturer
            else manufacturer
        )
        return f"{alias}@{short}"

    def _ambiguous_aliases(self) -> dict[str, list[tuple[dict, str]]]:
        """Every alias, in lower case, that selects rows that program
        differently, with those rows as (config_dict, manufacturer) pairs."""
        if self._ambiguous is None:
            by_name: dict[str, list[tuple[dict, str]]] = {}
            for manufacturer, ics in self.proms.items():
                for ic_config in ics:
                    for alias in ic_config.get("part_number", "").split(","):
                        by_name.setdefault(alias.strip().lower(), []).append(
                            (ic_config, manufacturer)
                        )
            self._ambiguous = {}
            for name, rows in by_name.items():
                if len(rows) < 2:
                    continue
                wires = [
                    self.convert_to_programmer(self._map_data(ic, m)) for ic, m in rows
                ]
                if any(w != wires[0] for w in wires[1:]):
                    self._ambiguous[name] = rows
        return self._ambiguous

    def names_needing_qualifier(self) -> dict[tuple[str, str], str]:
        """Every row with an alias that, typed as shown, also selects rows that
        program differently, keyed (manufacturer, part_number), with the
        qualified name that selects it. Such a row can only be named with
        `@MANUFACTURER`."""
        needing: dict[tuple[str, str], str] = {}
        for name, rows in self._ambiguous_aliases().items():
            for ic, m in rows:
                needing.setdefault(
                    (m, ic.get("part_number", "")),
                    self.qualified_chip_name(name, ic, m),
                )
        return needing

    def chip_names(self) -> list[str]:
        """Every name a user can type to select a chip, one for each alias of
        each row. An alias that also selects rows that program differently
        is given as the qualified name of each of its rows."""
        ambiguous = self._ambiguous_aliases()
        names: dict[str, None] = {}
        for manufacturer, ics in self.proms.items():
            for ic_config in ics:
                for alias in ic_config.get("part_number", "").split(","):
                    alias = alias.strip()
                    if alias.lower() in ambiguous:
                        alias = self.qualified_chip_name(alias, ic_config, manufacturer)
                    names[alias] = None
        return list(names)

    def ambiguous_alternatives(self, chip_name: str) -> list[str]:
        """Name the other rows `chip_name` selects that program differently
        from the one `get_eprom_config` uses, each as a qualified name that
        selects that row alone. Empty when the choice cannot matter.
        """
        matches = self.find_chip_configs(chip_name)
        if len(matches) < 2:
            return []
        chosen = self.convert_to_programmer(self._map_data(*matches[0]))
        return [
            self.qualified_chip_name(chip_name, ic_config, manufacturer)
            for ic_config, manufacturer in matches[1:]
            if self.convert_to_programmer(self._map_data(ic_config, manufacturer))
            != chosen
        ]

    def get_eprom(self, chip_name: str):
        """
        Retrieves processed data for a specific EPROM.
        This version always returns the "full" data, which includes detailed information
        but removes the simple 'flags' key (used for programmer communication).
        """
        config, manufacturer = self.get_eprom_config(chip_name)
        if config:
            data = self._map_data(config, manufacturer)
            # if not data:
            #     # Prune fields for concise output
            #     keys_to_pop = [
            #         "manufacturer",
            #         "verified",
            #         "pin-map",
            #         "name",
            #         "protocol-id",
            #         "vcc",
            #         "info-flags",
            #     ]
            #     for key in keys_to_pop:
            #         if key in data:
            #             data.pop(key)
            # else:
            #     if "flags" in data:
            #         data.pop("flags")
            return data
        return None

    def convert_to_programmer(self, full_eprom_data: dict) -> dict:
        """
        Converts the full EPROM data structure (from get_eprom)
        into the concise format suitable for sending to the programmer.
        """
        if not full_eprom_data:
            return {}

        # vpp_mv is the sole VPP source (integer millivolts from build_db.py).
        # 0 means the chip has no VPP.
        vpp_mv = full_eprom_data.get("vpp_mv", 0)

        # Keys to keep from the full data
        programmer_data = {
            "memory-size": full_eprom_data.get("memory-size", 0),
            "algorithm": full_eprom_data.get("protocol-id", 0),
            "pin-count": full_eprom_data.get("pin-count", 0),
            "vpp_mv": vpp_mv,
            "pulse-delay": full_eprom_data.get("pulse-delay", 0),
            # 'chip-id' is optional
        }

        if "chip-id" in full_eprom_data:
            programmer_data["chip-id"] = full_eprom_data["chip-id"]

        if full_eprom_data.get("operation-voltages"):
            programmer_data["operation-voltages"] = dict(
                full_eprom_data["operation-voltages"]
            )

        if "bus-config" in full_eprom_data:
            programmer_data["bus-config"] = full_eprom_data["bus-config"]

        # Emit the page-size wire field only when the DB supplies a
        # page_size -- emit-when-present, mirrors chip-id.
        # This guard is also a TRUTHINESS test (`.get(...)` is truthy-checked,
        # not `"page_size" in full_eprom_data`), so a page_size of 0 is
        # silently dropped -- 0 is an unreachable wire value from this host.
        # Absent chips send nothing; firmware falls back to its own named
        # AT28C page-size floor constant.
        if full_eprom_data.get("page_size"):
            programmer_data["page-size"] = full_eprom_data["page_size"]

        # FLAG_CAN_ERASE is set directly from electrical.type, the same canonical
        # field that `info` reads. A missing key degrades to flag-clear.
        #
        # Algorithm 5 (flash4) is the ONLY exclusion, and it is a HARDWARE-SAFETY one:
        # flash4 auto-erases per page during the page write, and setting the flag
        # routes the firmware into an erase that asserts the VPP regulator on a
        # 5V-only chip. 12V on a 5V part.
        #
        # The flag does NOT make `write` erase implicitly -- erase stays a
        # standalone step.
        #
        # The rule is `erase_support.erase_accepted`. The `info` "Can be erased" line uses the
        # same function.
        simple_flags = 0
        if erase_accepted(full_eprom_data):
            simple_flags |= FLAG_CAN_ERASE  # FLAG_CAN_ERASE is 0x02
        # Protocol 0x06 parts that decode the command cycles at 555h/2AAh.
        if full_eprom_data.get("unlock-addresses") == UNLOCK_555_ADDRESSES:
            simple_flags |= FLAG_UNLOCK_555
        # Protocol 0x05 parts with boot blocks and a programming lockout.
        if (
            full_eprom_data.get("boot-block-lockout")
            and full_eprom_data.get("protocol-id") == 0x05
        ):
            simple_flags |= FLAG_BOOT_BLOCK_LOCKOUT
        # 0x07/0x08 parts whose programming flow sets MARGIN MODE.
        if full_eprom_data.get("margin-mode"):
            simple_flags |= FLAG_MARGIN_MODE
        # 0x07/0x08 parts with a datasheet programming algorithm: its code in
        # the algorithm field of the flags (eprom_rows.ALGORITHMS).
        fast_algorithm = full_eprom_data.get("fast-algorithm")
        if fast_algorithm and full_eprom_data.get("protocol-id") in (0x07, 0x08):
            code = eprom_rows.ALGORITHMS[fast_algorithm][0]
            simple_flags |= code << eprom_rows.ALGORITHM_FLAG_SHIFT
        programmer_data["flags"] = simple_flags

        return programmer_data

    def search_eprom(self, chip_name_query: str) -> list:
        """Return the EPROMs whose part number contains `chip_name_query`.

        The match ignores case.
        """
        query = chip_name_query.lower()
        return [
            self._map_data(ic_config, manufacturer)
            for manufacturer, ics in self.proms.items()
            for ic_config in ics
            if query in ic_config.get("part_number", "").lower()
        ]

    def search_chip_id(self, chip_id_val: int) -> list:
        """
        Searches for EPROMs that match a given chip ID.
        Returns a list of raw EPROM data dictionaries with 'manufacturer' added.
        """
        selected_proms = []
        for manufacturer, ics in self.proms.items():
            for ic_config in ics:
                programming = ic_config.get("programming", {})
                if programming.get("chip_id_check") and programming.get(
                    "chip_id_value"
                ):
                    try:
                        if int(programming.get("chip_id_value"), 16) == chip_id_val:
                            # Return a copy of the raw config with manufacturer added
                            ic_copy = ic_config.copy()
                            ic_copy["manufacturer"] = manufacturer
                            selected_proms.append(ic_copy)
                    except ValueError:
                        logger.warning(
                            f"Invalid chip-id format for {ic_config.get('part_number', 'Unknown EPROM')}: {programming.get('chip_id_value')}"
                        )
        return selected_proms
