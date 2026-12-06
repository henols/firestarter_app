import json
import os
import sys
import xml.etree.ElementTree as ET

import requests

# 1. CONFIGURATION
# ==========================================
# Pinned to the SHA recorded in tools/DECODE-NOTES.md §0/§3 so the fetch is
# deterministic and the baseline re-pin is reproducible. Was /-/raw/master/ —
# switched to the pinned commit at DECODE-NOTES.md §3 discretion. Short form:
# a8efaedc.
CHIP_CATALOG_URL = (
    "https://gitlab.com/DavidGriffith/minipro/-/raw/"
    "a8efaedc236c1d9718bd28299dfbb99536b010ff/infoic.xml"
)
_DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "firestarter", "data")
OUTPUT_FILE = os.path.join(_DATA_DIR, "chip_database.json")
PINOUT_FILE = os.path.join(_DATA_DIR, "pinouts.json")
# Curated non-upstream chip supplement, merged post-decode (see
# the EXTRA_CHIPS block in main()). Physically-real chips absent from infoic.xml.
EXTRA_CHIPS_FILE = os.path.join(os.path.dirname(__file__), "extra_chips.json")
DATASHEET_OVERRIDES_FILE = os.path.join(
    os.path.dirname(__file__), "datasheet_overrides.json"
)

# 2. PINOUT LIBRARY (The Missing Physical Layer)

# 3. LOGIC MAPPERS

# This map translates the numeric protocol ID from upstream's XML
# into a human-readable string that Firestarter's database uses.
# [VERIFIED: upstream database.h#L24-L77 @ a8efaedc — IC2_ALG_* constants]
PROTOCOL_MAP = {
    0x05: "FLASH_AMD_STD",  # IC2_ALG_F29EE
    0x06: "FLASH_AMD_ALT",  # IC2_ALG_W29F32P
    0x07: "EPROM_STD",  # IC2_ALG_ROM28P_1
    0x08: "EPROM_QUICK",  # IC2_ALG_ROM32P
    0x0B: "EPROM_LEGACY",  # IC2_ALG_ROM24P_1
    0x0D: "EEPROM_POLL",  # IC2_ALG_EE28C32P
    0x0E: "SRAM_32PIN",  # IC2_ALG_RAM32_1
    0x10: "FLASH_INTEL",  # IC2_ALG_28F32P
    0x27: "SRAM_24PIN",  # IC2_ALG_ROM24P_2
    0x28: "SRAM_STD",  # IC2_ALG_ROM28P_2
    0x29: "SRAM_512K_1M",  # IC2_ALG_RAM32_2
    # Excluded IDs documented here for traceability:
    # 0x11: IC2_ALG_FWH  — LPC 4-wire serial bus + 3.3V; infeasible on RURP
    # 0x2A: IC2_ALG_GAL16  — GAL16V8 PLD (type=3); no DIP memory chips
    # 0x2C: IC2_ALG_GAL22  — GAL22V10 PLD (type=3); no DIP memory chips
    # 0x2E: IC2_ALG_PIC32X_2 — PIC32 MCU (type=2); no DIP memory chips
    # 0x35: IC2_ALG_ITE  — ITE EC MCU TQFP128 (type=2); no DIP memory chips
    # 0x39: NO IC2_ALG CONSTANT — phantom; INFOIC2PLUS-unreachable
    # 0x3C: NOT IN UPSTREAM SOURCE — invented; remove entirely
}

VPP_MV = {
    0x00: 12000,
    0x10: 9000,
    0x20: 9500,
    0x30: 10000,
    0x40: 11000,
    0x50: 11500,
    0x60: 12500,
    0x70: 13000,
    0x80: 13500,
    0x90: 14000,
    0xA0: 14500,
    0xB0: 15500,
    0xC0: 16000,
    0xD0: 16500,
    0xE0: 17000,
    0xF0: 18000,
    0xF1: 25000,
    0xF2: 21000,
}

_VPP_EXACT_LOW_BYTES = frozenset(k for k in VPP_MV if k & 0x0F)

# RURP boost regulator theoretical ceiling (build_db.py comment + hw evidence).
# Chips requiring VPP above this cannot be programmed on any RURP revision.
RURP_VPP_CEILING_MV = 25000

# Algorithm sentinel for non-supported chips.
# dispatch(0x00, None) falls into the mem_type fallback chain (protocol==0 path):
#   _ALGO_MEM_TYPE.get(0x00) → None → {1:..., 4:..., 3:..., 5:...}.get(None, "ERROR")
#   → "ERROR"
# No real handler (configure_eprom / configure_eeprom28c / configure_flash* /
# configure_sram) is ever reached for a non-supported chip. HARD: do NOT
# route any flagged chip to a working handler.
NON_DISPATCHABLE_ALGO = 0x00

# [VERIFIED: canonical IC2_ALG_* constants from database.h#L24-L77 @ a8efaedc]
# 0x35 (IC2_ALG_ITE) and 0x39 (phantom — no IC2_ALG constant) removed:
# neither produces chips in the INFOIC2PLUS 24-to-32-pin DIP filter.
# 0x34 = XICOR X88C64P — DIP-parallel NovRAM; unimplemented protocol but
# confirmed DIP-parallel memory. Added here so the chip passes the
# KNOWN_PROTOCOLS gate and gets classified as protocol-not-implemented.
KNOWN_PROTOCOLS = {
    0x05,
    0x06,
    0x07,
    0x08,
    0x0B,
    0x0D,
    0x0E,
    0x10,
    0x27,
    0x28,
    0x29,
    0x34,  # XICOR X88C64P — DIP-parallel NovRAM; included as protocol-not-implemented
    # NOT 0x35 or 0x39 — removed
}

VCC_VOLTAGES = {
    0x00: 5000,
    0x01: 3300,
    0x02: 4000,  # BUG-1 fix: was missing from v1.12
    0x03: 4500,  # BUG-1 fix: was missing from v1.12
    0x04: 5500,
    0x05: 6500,
    0x06: 1800,
    0x07: 2500,
    0x08: 3000,
    0x09: 1200,
    0x0A: 4750,
    0x0B: 5250,
    0x0C: 5750,
    0x0D: 6000,
    0x0E: 6250,
}

# VCC_VOLTAGES index 0x02 is the TL866's low-margin VCC *verify* rail, not an
# operating supply — no part here has a 4.0 V nominal VCC. Any chip whose
# decoded vcc_mv lands on this rail is being misreported. Written as a lookup
# rather than a literal so it cannot drift from the table.
_VCC_MARGIN_RAIL_MV = VCC_VOLTAGES[0x02]

# The shield supplies a fixed 5V VCC. A chip whose operating VCC is below this
# runs out of its rating on every operation. Must agree with the VCC guard in
# firestarter/chip_resolver.py.
SHIELD_MIN_VCC_MV = 4500

# DIP28_VARIANT_MAP, PIN_MAP_TO_PINOUT, and PIN_MAP_PROTO_TO_PINOUT
# have been DELETED. The principled resolve_pinout_key
# function below is the sole pinout-selection path.

with open(PINOUT_FILE) as _f:
    _PINOUTS = json.load(_f)
VALID_PINOUT_KEYS = set(_PINOUTS)

# Pin-map fields whose pins the row's infoic <maps> entry must bond. vpp-pin is
# exempt: maps 5/7/9/11 omit pin 1, which 28F256-28F020 use for VPP.
_BONDED_PIN_FIELDS = ("ce-pin", "oe-pin", "rw-pin", "pgm-pin", "data-bus-pins")

# Chip pins {pin_count: (CE, OE)} that the shield wires to its CE and OE
# drivers. Must agree with ROM_CE / ROM_OE in firestarter/database.py
# pin_conversions.
SHIELD_CE_OE_PINS = {24: (18, 20), 28: (20, 22), 32: (22, 24)}

# The 0x10 (Intel 28F) handler routes VPP to socket pin 1 (CTRL_VPP_P1_ENABLE).
# A smaller part sits bottom-aligned in the socket, so only on a 32-pin part is
# that chip pin 1. Must agree with the 0x10 guard in firestarter/chip_resolver.py.
INTEL_28F_VPP_PIN = 1

# 4. PROCESSING FUNCTIONS


def is_24pin_we_vpp_hazard(
    pin_count: int, proto_id: int, flags: int, pm_idx: int, variant: int
) -> bool:
    """True when a row must be demoted to adapter-required by the damage guard.

    A 24-pin erasable part filed under an EPROM algorithm (0x07/0x08/0x0B)
    would get 12V VPP on pin 21, which is WE on a 5V EEPROM. Rows on the
    28C-family layout (pm_idx 23, variant_lo 0x10) are exempt: they resolve to
    DIP24_2816 and classify() sends them to 0x0D, which never drives VPP on WE.
    """
    return (
        pin_count == 24
        and proto_id in (0x07, 0x08, 0x0B)
        and bool(flags & 0x10)
        and not (pm_idx == 23 and (variant & 0xFF) == 0x10)
    )


# The type=4 (MP_SRAM) rows split into two groups by protocol_id. These three
# RAM-test protocols carry every plain SRAM, and also the "(TEST)" row of each
# NVRAM. Every other type=4 protocol (0x07, 0x0B, 0x0E, 0x2F) is a read/write
# row, and only parts that keep their data have one: battery-backed NVRAM,
# timekeeper RAM and FRAM. infoic has no flag for this. See DECODE-NOTES.md §12.
_SRAM_RAM_TEST_PROTOCOLS = frozenset({0x27, 0x28, 0x29})


def _base_part_names(name):
    """The aliases of an infoic name, without their @PACKAGE and (MODE) suffixes."""
    return {a.split("@")[0].split("(")[0].strip() for a in name.split(",")} - {""}


def collect_read_write_sram_parts(root):
    """Base part names of every type=4 row that is not a RAM-test row."""
    parts = set()
    for ic in root.findall(".//database[@type='INFOIC2PLUS']//ic"):
        try:
            type_int = int(ic.get("type"), 16)
            proto_id = int(ic.get("protocol_id"), 16)
        except (TypeError, ValueError):
            continue
        if type_int == 4 and proto_id not in _SRAM_RAM_TEST_PROTOCOLS:
            parts |= _base_part_names(ic.get("name"))
    return parts


def sram_non_volatile(upstream_proto_id, name, read_write_parts):
    """True when an SRAM-class part keeps its data without power.

    A read/write row is non-volatile. A RAM-test row is non-volatile only when
    the same part also has a read/write row, as DS1225(TEST) has DS1225(RW).
    """
    if upstream_proto_id not in _SRAM_RAM_TEST_PROTOCOLS:
        return True
    return not _base_part_names(name).isdisjoint(read_write_parts)


def parse_maps(root):
    """Return {map index: ZIF pins of its mask} from infoic.xml's <maps> section.

    pm_idx (the pin_map low byte) indexes this table. A map with an empty mask
    (map 0, the SRAM/NVRAM cluster) carries no connectivity and is left out.
    """
    maps = {}
    for m in root.findall(".//maps/map"):
        mask = (m.findtext("mask") or "").strip()
        if mask:
            maps[int(m.get("index"))] = frozenset(int(z) for z in mask.split(","))
    return maps


def bonded_chip_pins(zif_mask, pin_count):
    """Chip pins that a ZIF-40 mask bonds, for a top-justified part.

    The lower half of the part wraps to the bottom of the socket, so ZIF pin z
    there is chip pin z - (40 - pin_count).
    """
    half = pin_count // 2
    pins = set()
    for z in zif_mask:
        if z <= half:
            pins.add(z)
        elif z > 40 - half:
            pins.add(z - (40 - pin_count))
    return frozenset(pins)


def _pin_list(field):
    return field if isinstance(field, list) else [field]


def nc_address_pins(pinout_key, bonded):
    """Address-bus pins of pinout_key that the row's infoic map leaves unbonded."""
    pins = _PINOUTS[pinout_key]["pins"]
    return [p for p in pins.get("address-bus-pins", []) if p not in bonded]


def unbonded_function_pins(pinout_key, bonded):
    """Control and data pins of pinout_key that the row's infoic map leaves unbonded.

    Any result is a wrong pin map: the host would strobe a pin that is not
    connected on the chip.
    """
    pins = _PINOUTS[pinout_key]["pins"]
    return sorted(
        {
            p
            for field in _BONDED_PIN_FIELDS
            for p in _pin_list(pins.get(field, []))
            if p not in bonded
        }
    )


def shield_misdriven_pins(pinout_key, pin_count, address_lines):
    """Chip pins of pinout_key that the shield cannot drive with their function.

    The shield wires one socket position per package to its CE driver and one
    to its OE driver, not to an address latch (ROM_CE / ROM_OE in
    firestarter/database.py pin_conversions). A layout whose CE or OE is on
    another pin, or that uses one of those two pins for one of its first
    address_lines address lines, needs an adapter.
    """
    ce, oe = SHIELD_CE_OE_PINS[pin_count]
    pins = _PINOUTS[pinout_key]["pins"]
    bad = {p for p in pins.get("address-bus-pins", [])[:address_lines] if p in (ce, oe)}
    for field, driver in (("ce-pin", ce), ("oe-pin", oe)):
        bad.update(p for p in _pin_list(pins.get(field, [])) if p != driver)
    return sorted(bad)


def intel28f_vpp_conflict_pins(pinout_key, pin_count, address_lines):
    """Chip pins of pinout_key that the 0x10 handler would put 12V on.

    The 0x10 handler routes VPP to socket pin 1, which is chip pin 1 of a
    32-pin part. A layout that uses that pin for one of its first
    address_lines address lines would take 12V on an address line.
    """
    if pin_count != 32:
        return []
    pins = _PINOUTS[pinout_key]["pins"]
    if INTEL_28F_VPP_PIN in pins.get("address-bus-pins", [])[:address_lines]:
        return [INTEL_28F_VPP_PIN]
    return []


def decode_vpp_mv(voltages):
    """The VPP in mV that the low byte of an infoic `voltages` field selects.

    0xF1 and 0xF2 are whole-byte indices. Every other byte selects through its
    high nibble only, because the low nibble is a VCC index (vpp_byte_vcc_mv).
    """
    vpp_byte = voltages & 0xFF
    if vpp_byte in _VPP_EXACT_LOW_BYTES:
        return VPP_MV[vpp_byte]
    return VPP_MV.get(vpp_byte & 0xF0, 0)


def vpp_byte_vcc_mv(voltages):
    """The VCC that the low nibble of the VPP byte selects, or None.

    The upstream implementation sends that nibble to the T48/T56 as its own byte, except when the
    VPP byte is 0xF0-0xFF, where the whole byte is the VPP index. Its values
    are VCC_VOLTAGES indices: 0x1 (3.3V) on the LV/BV/VF parts, 0x8 (3.0V) on
    SST39VF040. See DECODE-NOTES.md §9.6.
    """
    vpp_byte = voltages & 0xFF
    if vpp_byte & 0xF0 == 0xF0 or not vpp_byte & 0x0F:
        return None
    return VCC_VOLTAGES.get(vpp_byte & 0x0F)


def address_width(mem_size):
    """Address lines a chip of mem_size bytes needs, from its infoic size."""
    return (mem_size - 1).bit_length()


def sram28_key(mem_size):
    """Pin map of a 28-pin JEDEC SRAM/FRAM, chosen by its address width.

    Pin 26 is A13 on a 15-bit (62256) part and CS2 or NC on a 13-bit (6264)
    part, and pin 1 is A14 or NC. infoic gives no other field that tells them
    apart: FM1608 and FM1808 share variant 0x4126 and pin_map 0, and map 0
    carries no connectivity.
    """
    return "DIP28_6264" if address_width(mem_size) <= 13 else "DIP28_28C256"


# The keys infoic pin maps 21 and 22 (variant_lo 0x13) resolve to.
_2764_FAMILY = frozenset({"DIP28_2764", "DIP28_27128", "DIP28_27011"})


def resolve_pinout_key(
    pin_count,
    variant,
    flags_int,
    pm_idx=None,
    proto_id=None,
    type_int=1,
    mem_size=0,
    pin_map_raw=None,
):
    """Resolve the firestarter pinout key for a chip.

    A pure function of decoded catalog fields (pin_count, pm_idx, variant_lo,
    type_int, mem_size, proto_id, pin_map_raw) — no per-IC names, no per-family
    tables. pm_idx is the low byte of infoic.xml's pin_map attribute and
    identifies the layout cluster; variant_lo (variant & 0xFF) sub-discriminates
    within it, and the full pin_map_raw splits a cluster that shares both.

    Returns a key such as "DIP24_2816", or None when the chip cannot be
    classified — None triggers the fail-safe skip in main().
    """
    variant_lo = variant & 0xFF
    key = None

    if pin_count == 24:
        if pm_idx == 23:
            if variant_lo == 0x01:
                key = "DIP24_2732"  # 4KB UV-EPROM
            elif variant_lo == 0x10:
                # 28C-family EEPROM (AT28C04/16, XL2804/2816, AM28C16A, etc.)
                # variant_lo=0x10 is the reliable 28C-EEPROM discriminator —
                # do NOT rely on flags&0x10 here; many 28C parts have flags=0x0000
                # (e.g. AM28C16A, CAT28C16A, XL2804A).
                # [VERIFIED: infoic.xml — all (pm_idx=23, variant_lo=0x10) chips
                #  are the 28C family sharing the DIP24_2816 layout]
                key = "DIP24_2816"  # 5V EEPROM, rw-pin=21 (WE), no vpp-pin
            else:
                key = "DIP24_2716"  # default: 2KB UV-EPROM (variant_lo=0x00)
        elif pm_idx == 0:
            key = "DIP24_6116"  # SRAM-class (type=4 or proto=0x27)
        else:
            key = None  # fail-safe

    elif pin_count == 28:
        if pm_idx == 22:
            # 27C512/256/128/64 UV-EPROM family — variant_lo sub-discriminates.
            # CRITICAL: 0x10→27512 (VPP on pin 22) and
            # 0x11→27256 (VPP on pin 1) must not be swapped — 12V to wrong pin.
            # [VERIFIED: infoic.xml — pm_idx=22 is the 27Cxxx family group]
            if variant_lo == 0x10:
                key = "DIP28_27512"  # VPP on pin 22 (OE/VPP shared)
            elif variant_lo == 0x11:
                key = "DIP28_27256"  # VPP on pin 1
            elif pin_map_raw == 0x90000C16:
                # [VERIFIED: infoic.xml — only the 27011 rows carry this
                #  pin_map in the pm_idx=22, variant_lo=0x13 cluster]
                key = "DIP28_27011"
            else:
                key = "DIP28_27128"  # A13 on pin 26
        elif pm_idx == 21:
            # 2764/27C64 family; pm_idx unique to this family.
            # [VERIFIED: infoic.xml <maps> index 21 leaves pin 26 unbonded;
            #  index 22 bonds it as A13]
            key = "DIP28_2764"
        elif pm_idx == 20:
            key = "DIP28_28C256"  # 28C256 EEPROM; no VPP
        elif pm_idx == 19:
            key = "DIP28_28C64"  # 28C64 EEPROM; no VPP
        elif pm_idx == 18:
            key = "DIP28_28C64"  # 28C16/17 small EEPROM; same layout
        elif pm_idx == 0:
            # SRAM/NVRAM (type=4 or SRAM proto) or 5V flash (proto=0x05)
            if type_int == 4 or proto_id in {0x27, 0x28, 0x29}:
                key = sram28_key(mem_size)
            elif proto_id == 0x05:
                key = "DIP28_28C256"  # AT29C256 5V flash; same layout class
            else:
                key = None
        else:
            key = None  # fail-safe

    elif pin_count == 32:
        if pm_idx == 0:
            # SRAM/NVRAM (type=4; proto 0x0E/0x29) — JEDEC 32-pin SRAM layout
            key = "DIP32_SST39SF040"  # WE=31, no VPP
        elif pm_idx in {5, 7, 9, 10, 11, 12, 13}:
            # Mixed flash/EPROM families — proto_id discriminates
            if proto_id in {0x05, 0x06}:
                key = "DIP32_SST39SF040"  # 5V flash; no VPP, WE=31
            elif proto_id == 0x10 and pm_idx == 13:
                # SST28SF040 / SST28LF040 / SST28VF040 SuperFlash: A18 on pin 1
                # and WE on pin 31, like the 0x06 rows on the same map.
                # [VERIFIED: infoic.xml — pm_idx=13 / proto 0x10 is the SST28
                #  rows only; map 13 bonds chip pins 1 and 31]
                key = "DIP32_SST39SF040"
            elif proto_id == 0x10:
                # Intel 28F command set: VPP on pin 1, WE on pin 31. DIP32_STD
                # has no WE, so pin 31 stayed low through every read.
                # [VERIFIED: infoic.xml — proto 0x10 on maps 5/7/9/10/11/12 is
                #  the 28F256-28F020 family, 18 address lines or fewer]
                key = "DIP32_28F020"
            elif proto_id == 0x0D:
                # 5V EEPROM; WE=31, no VPP.
                # [VERIFIED: infoic.xml <maps> 9/11/13 bond pin 31, not pin 30]
                key = "DIP32_28C040"
            elif proto_id in {0x07, 0x08}:
                if proto_id == 0x08 and variant_lo == 0x03:
                    key = "DIP32_27C801"
                elif proto_id == 0x08 and variant_lo == 0x02:
                    key = "DIP32_STD"
                elif proto_id == 0x08 and pm_idx == 12 and variant_lo == 0x00:
                    # Mask-ROM-compatible 27C301 / 27C1000 layout: OE on pin 2,
                    # A16 on pin 24. variant_lo 0x01 in the same map is the
                    # JEDEC 27C020 layout (A16 on pin 2, OE on pin 24).
                    # [VERIFIED: infoic.xml — pm_idx 12 / proto 0x08 /
                    #  variant_lo 0x00 is MBM27C1000, MBM27C2000, HN27C301G,
                    #  HN27C301AG and M27C1000 only]
                    key = "DIP32_27C301"
                elif proto_id == 0x08 and address_width(mem_size) <= 18:
                    # Pin 31 is PGM up to 18 address bits and A18 above.
                    key = "DIP32_27C020"
                else:
                    key = "DIP32_STD"
            else:
                key = None
        else:
            key = None  # fail-safe

    if key is not None and key not in VALID_PINOUT_KEYS:
        print(f"WARN: resolved pinout key '{key}' not in pinouts.json", file=sys.stderr)

    return key


def classify(type_int, proto_id, pm_idx, flags, pinout_key, mem_size):
    """The sole chip-classification path.

    Keyed on the fields the upstream implementation classifies by: `type` (MP_MEMORY=0x01 /
    MP_SRAM=0x04), `protocol_id` (the algorithm/dispatch axis), `pm_idx`
    (layout cluster, also used by resolve_pinout_key) and `flags` (bit 0x10 =
    electrically erasable). The variant HIGH byte is the upstream implementation's T56/T76
    `algo_number` and is deliberately NOT an input — see DECODE-NOTES.md §2.

    Returns (etype, algorithm, pinout_key) where:
      - etype is the electrical.type string,
      - algorithm is the firmware-dispatch protocol_id integer,
      - pinout_key is possibly re-routed. Only the type=4 28-pin SRAM/FRAM arm
        re-routes it; every other arm returns it unchanged.

    Arm order:
      1. SRAM/FRAM/NVRAM — type=4 (MP_SRAM) authoritative, or an SRAM-family
         protocol; algorithm 0x28 (SRAM_STD) when the chip arrived with an
         EPROM-family proto (0x07/0x08/0x0B), else proto_id.
      2. 5V-EEPROM pinout clusters — DIP24_2816 / DIP28_28C64 / DIP28_28C256, or
         a 2764-family pinout with the erasable bit set → EEPROM / 0x0D
         (configure_eeprom28c, no VPP).
      3. EPROM-family proto (0x07/0x08/0x0B) → EEPROM if flags&0x10 else UV-EPROM,
         algorithm proto_id (keeps 12V VPP; W27C512 etc. land here).
      4. Flash families (0x05/0x06/0x0D/0x10) → Flash/EEPROM, algorithm proto_id.
      4b. proto 0x34 (XICOR NovRAM/EEPROM) → EEPROM, algorithm proto_id.
          Display-only: the chip stays protocol-not-implemented and
          non-dispatchable. See DECODE-NOTES.md §4.
      5. default → UV-EPROM, algorithm proto_id.

    [upstream constants header MP_SRAM=0x04; database.c variant>>8 = algo_number]
    """
    # 1. SRAM / FRAM / NVRAM class (was Rule 3). type=4 (MP_SRAM) is authoritative.
    if type_int == 4 or proto_id in {0x0E, 0x27, 0x28, 0x29}:
        if proto_id in {0x07, 0x08, 0x0B}:
            algorithm = 0x28
            # Rule 3 pinout re-route for 28-pin SRAM/FRAM that arrived with an
            # EPROM-family proto (FM1608 -> DIP28_6264; FM16W08/1808 ->
            # DIP28_28C256). 24-pin SRAM (FM1208) already resolves to DIP24_6116
            # via resolve_pinout_key (pm_idx=0) — leave it.
            if pinout_key is not None and pinout_key.startswith("DIP28"):
                pinout_key = sram28_key(mem_size)
        else:
            algorithm = proto_id
        return "SRAM", algorithm, pinout_key

    # 2. 5V-EEPROM pinout clusters (was Rule 1 + Rule 2 / WARNING-5).
    #    These pinouts have no programming VPP; route to configure_eeprom28c (0x0D).
    #    SCOPE (matches the deleted Rule 1 + Rule 2 exactly — do NOT broaden):
    #      - DIP24_2816 (was Rule 1): force 0x0D for any proto (24-pin 28C family).
    #      - DIP28_28C64 / DIP28_28C256 / (a _2764_FAMILY key with flags&0x10)
    #        (was Rule 2). _2764_FAMILY is the old single DIP28_2764 key split by
    #        infoic pin_map into three keys; it covers the same rows.
    #        flip ONLY EPROM-family proto (0x07/0x08/0x0B) chips. Genuine 5V FLASH
    #        on the same DIP28 layout (AT29C256/AT29LV256, proto 0x05) is NOT a 28C
    #        EEPROM — it must keep its Flash algorithm (handled by arm 4 below). The
    #        old Rule 2 keyed on proto==0x07, so flash-proto chips were never flipped.
    if pinout_key == "DIP24_2816":
        return "EEPROM", 0x0D, pinout_key
    if proto_id in {0x07, 0x08, 0x0B} and (
        pinout_key in {"DIP28_28C64", "DIP28_28C256"}
        or (pinout_key in _2764_FAMILY and (flags & 0x10))
    ):
        return "EEPROM", 0x0D, pinout_key

    # 3. EPROM-family proto — flags&0x10 distinguishes CMOS EEPROM from UV-EPROM.
    if proto_id in {0x07, 0x08, 0x0B}:
        return ("EEPROM" if (flags & 0x10) else "UV-EPROM"), proto_id, pinout_key

    # 4. Flash families.
    if proto_id in {0x05, 0x06, 0x0D, 0x10}:
        return "Flash/EEPROM", proto_id, pinout_key

    # 4b. X88C64 (proto 0x34 XICOR NovRAM/EEPROM) — display-only EEPROM type;
    #     algorithm stays proto_id; chip remains protocol-not-implemented.
    if proto_id == 0x34:
        return "EEPROM", proto_id, pinout_key

    # 5. default.
    return "UV-EPROM", proto_id, pinout_key


def interpret_timing(raw_hex, protocol_id):
    # [VERIFIED: upstream database.c#L866 @ a8efaedc]
    # Raw pulse_delay is microseconds for ALL protocols — no multiplier.
    # Contract: returns an int, always microseconds.
    # `0` means "algorithm-controlled" (protocols that do not consume
    # pulse-delay) -- an unparseable pulse_delay on a protocol that DOES
    # consume it (0x07/0x08/0x0B) is fatal, not a silent 0, so that sentinel
    # keeps exactly one meaning.
    try:
        val = int(raw_hex, 16)
    except (TypeError, ValueError):
        # Narrowed from bare `except Exception` so an unparseable
        # pulse_delay is visible (not silently masked as a valid 0 us timing) —
        # an upstream infoic.xml decode fault would otherwise ship wrong timing
        # to the firmware unnoticed. After the string/int collapse a returned
        # `0` would otherwise mean either "algorithm-controlled" (417 chips) or
        # "decode fault on a 0x07/0x08/0x0B chip", so this branch is now fatal
        # instead of masked — main() aborts before the JSON write and no wrong
        # database is emitted.
        raise ValueError(
            f"chip with protocol {protocol_id:#04x} has unparseable "
            f"pulse_delay {raw_hex!r} — refusing to default to 0 us"
        ) from None

    if protocol_id in (0x07, 0x08, 0x0B):
        return val

    return 0


_OVERRIDABLE_DECODED_FIELDS = (
    "electrical.size_bytes",
    "electrical.pin_count",
    "electrical.vpp_mv",
    "electrical.vcc_mv",
    "electrical.vdd_mv",
    "programming.pulse_duration_us",
    "programming.page_size",
)


def _validate_datasheet_overrides_shape(path, data):
    if not isinstance(data, dict):
        raise ValueError(
            f"{path}: top-level JSON value is {type(data).__name__}, not "
            f"an object — refusing to load a malformed override file"
        )
    keys = list(data)
    sorted_keys = sorted(keys)
    for i, (found, expected) in enumerate(zip(keys, sorted_keys)):
        if found != expected:
            raise ValueError(
                f"{path}: top-level key {found!r} at position {i} breaks "
                f"ascending order — expected {expected!r} there — refusing "
                f"to load an unsorted override file"
            )
    app_root = os.path.dirname(os.path.dirname(os.path.abspath(path)))
    for entry_key, entry in data.items():
        if not isinstance(entry, dict):
            raise ValueError(
                f"{entry_key}: override entry is {type(entry).__name__}, "
                f"not an object — refusing to load a malformed override "
                f"entry"
            )
        for required_key in ("datasheet", "fields"):
            if required_key not in entry:
                raise ValueError(
                    f"{entry_key}: override entry is missing required key "
                    f"{required_key!r} — refusing to load an incomplete "
                    f"override entry"
                )
        fields = entry["fields"]
        if not isinstance(fields, dict) or not fields:
            raise ValueError(
                f"{entry_key}: fields map {fields!r} is empty or not an "
                f"object — refusing to load an override entry with "
                f"nothing to apply"
            )
        for field_path, pair in fields.items():
            if not isinstance(pair, dict) or set(pair) != {"was", "is"}:
                raise ValueError(
                    f"{entry_key}: field {field_path!r} value {pair!r} is "
                    f"not a {{'was', 'is'}} pair — refusing to load a "
                    f"malformed field entry"
                )
        datasheet = entry["datasheet"]
        is_unsourced = datasheet == "UNSOURCED"
        is_valid_path = (
            isinstance(datasheet, str)
            and not os.path.isabs(datasheet)
            and os.path.exists(os.path.join(app_root, datasheet))
        )
        if not is_unsourced and not is_valid_path:
            raise ValueError(
                f"{entry_key}: datasheet {datasheet!r} is neither a "
                f"repository-relative path nor the exact token "
                f"'UNSOURCED' — refusing to load an unverifiable citation"
            )
        if is_unsourced and not entry.get("note"):
            raise ValueError(
                f"{entry_key}: datasheet is 'UNSOURCED' but note is "
                f"{entry.get('note')!r} — refusing to load an unsourced "
                f"entry with no explanation"
            )


def load_datasheet_overrides(path):
    if not os.path.exists(path):
        return {}
    with open(path) as f:
        data = json.load(f)
    _validate_datasheet_overrides_shape(path, data)
    return data


def check_all_override_keys_consumed(overrides, consumed_keys):
    unmatched = sorted(set(overrides) - set(consumed_keys))
    if unmatched:
        raise ValueError(
            f"{unmatched!r} matched no row's MANUFACTURER/ALIAS in the "
            f"decoded database — refusing to write {OUTPUT_FILE} with a "
            f"dead override entry"
        )


def apply_datasheet_override(
    overrides, mfg_name, alias_set, decoded, consumed_keys=None
):
    if consumed_keys is None:
        consumed_keys = set()
    written_by = {}
    for alias in sorted(alias_set):
        entry_key = f"{mfg_name}/{alias}"
        entry = overrides.get(entry_key)
        if entry is None:
            continue
        consumed_keys.add(entry_key)
        for field_path, pair in entry.get("fields", {}).items():
            if field_path not in decoded:
                raise ValueError(
                    f"{entry_key}: override names field path {field_path!r}, "
                    f"which is not one of the overridable decoded fields "
                    f"{list(_OVERRIDABLE_DECODED_FIELDS)!r} — refusing to "
                    f"apply an unknown field path"
                )
            if field_path in written_by:
                raise ValueError(
                    f"{written_by[field_path]!r} and {entry_key!r} both "
                    f"target {field_path!r} on the same row — refusing to "
                    f"apply two overrides to one field"
                )
            was = pair["was"]
            is_ = pair["is"]
            live = decoded[field_path]
            if type(was) is not type(live):
                raise ValueError(
                    f"{entry_key}: {field_path!r} recorded prior {was!r} "
                    f"({type(was).__name__}) does not match the live "
                    f"decode's type {type(live).__name__} ({live!r}) — "
                    f"refusing to coerce"
                )
            if type(is_) is not type(live):
                raise ValueError(
                    f"{entry_key}: {field_path!r} override value {is_!r} "
                    f"({type(is_).__name__}) does not match the live "
                    f"decode's type {type(live).__name__} ({live!r}) — "
                    f"refusing to coerce"
                )
            if was != live:
                raise ValueError(
                    f"{entry_key}: recorded prior {was!r} for {field_path!r} "
                    f"does not match the live decode {live!r} — refusing to "
                    f"apply a stale override"
                )
            if was == is_:
                raise ValueError(
                    f"{entry_key}: {field_path!r} override value {is_!r} "
                    f"equals the recorded prior {was!r} — refusing a no-op "
                    f"override"
                )
            decoded[field_path] = is_
            written_by[field_path] = entry_key
    return decoded


def main():
    print("Downloading pinned chip catalog (infoic.xml)...")
    try:
        r = requests.get(CHIP_CATALOG_URL, timeout=30)
        r.raise_for_status()
    except requests.RequestException as exc:
        response = exc.response
        detail = (
            f"HTTP {response.status_code}" if response is not None else type(exc).__name__
        )
        print(f"Error downloading chip catalog: {detail}", file=sys.stderr)
        sys.exit(1)

    try:
        root = ET.fromstring(r.content)
    except ET.ParseError as exc:
        print(f"Error parsing chip catalog XML: {exc}", file=sys.stderr)
        sys.exit(1)

    complete_db = {}
    total_chips = 0
    infoic_maps = parse_maps(root)
    read_write_sram_parts = collect_read_write_sram_parts(root)
    _unbonded_failures = []
    _datasheet_overrides = load_datasheet_overrides(DATASHEET_OVERRIDES_FILE)
    _consumed_override_keys = set()

    print("Processing and enriching data...")

    for db in root.findall(".//database[@type='INFOIC2PLUS']"):
        for mfg in db.findall(".//manufacturer"):
            mfg_name = mfg.get("name")
            chips = []

            for ic in mfg.findall(".//ic"):
                name = ic.get("name")

                # --- FILTER: DIP PARALLEL ONLY ---
                try:
                    pkg_val = int(ic.get("package_details"), 16)
                    pin_count = (pkg_val & 0x7F000000) >> 24
                    is_smd = pkg_val & 0x80000000
                    is_serial = (pkg_val & 0x0000FF00) >> 8
                    type_int = int(ic.get("type"), 16)
                except Exception:
                    continue

                # Strict Filter: 24-32 pins, No SMD, Memory/SRAM types only
                if not (24 <= pin_count <= 32):
                    continue
                if is_smd or is_serial:
                    continue
                if type_int not in [1, 4]:
                    continue  # 1=Memory, 4=SRAM

                # --- DECODE RAW DATA ---
                variant = int(ic.get("variant"), 16)
                proto_id = int(ic.get("protocol_id"), 16)
                flags = int(ic.get("flags"), 16)
                # Raw, un-curated upstream page_size. This raw field also
                # feeds programming.page_size.
                raw_page_size = int(ic.get("page_size", "0x0"), 16)
                voltages = int(ic.get("voltages"), 16)
                mem_size = int(ic.get("code_memory_size"), 16)
                # pm_idx: low byte of upstream pin_map field — clusters chips by
                # physical layout family (per the catalog schema). Used by
                # resolve_pinout_key as the primary chip-family selector.
                pin_map_raw = int(ic.get("pin_map", "0"), 16)
                pm_idx = pin_map_raw & 0xFF

                # Initialize support classification fields.
                # These defaults are overridden at the two inclusion gates below
                _support_status = "supported"
                _unsupported_reason = None

                # Site A: Unknown-protocol gate.
                # X88C64P (proto 0x34) is a confirmed DIP-parallel NovRAM —
                # include it as protocol-not-implemented (not a WARN-skip).
                # All other unknown-protocol chips (DataFlash 0x04, FWH 0x11,
                # PLCC 0x0A) keep their WARN skip because they are serial/SMD
                # or adapter-class parts that cannot physically run on RURP.
                # 0x34 is in KNOWN_PROTOCOLS so the gate now passes it through;
                # the _support_status assignment handles classification.
                if proto_id not in KNOWN_PROTOCOLS:
                    print(
                        f"WARN: skipping {name} — unknown protocol_id 0x{proto_id:02X}",
                        file=sys.stderr,
                    )
                    continue
                if proto_id == 0x34:
                    _support_status = "protocol-not-implemented"
                    # Reason string begins with SC-required wording so the host can
                    # render it verbatim.
                    # Must contain "not implemented" substring — existing test
                    # test_read_protocol_not_implemented_typed_refusal asserts it.
                    _unsupported_reason = (
                        "protocol not implemented: 0x34 (XICOR X88C64P — parallel DIP24 5V EEPROM, "
                        "8051 multiplexed-bus interface (ALE/WR/RD); feasible-candidate, handler not implemented)"
                    )

                # HARDWARE-DAMAGE GUARD. A 24-pin erasable part filed upstream under
                # an EPROM algorithm (0x07/0x08/0x0B) would dispatch to
                # configure_eprom, which engages the 12V VPP regulator. On a
                # 24-pin 5V EEPROM, pin 21 is WE, so that is 12V onto a 5V pin.
                #
                # Rows on the 28C-family layout (pm_idx 23, variant_lo 0x10) are
                # exempt. resolve_pinout_key gives them DIP24_2816 whatever the
                # proto, and classify() sends every DIP24_2816 row to 0x0D, which
                # never energises VPP on WE. AT28C04/16, 28C04A/16A and UPD28C04
                # differ from their supported siblings (X2816A, CAT28C16A...) only
                # in flags & 0x10, which is not a reliable discriminator here.
                #
                # The guard stays as a fail-closed tripwire for any other 24-pin
                # erasable EPROM-proto row: proto_id is demoted to
                # NON_DISPATCHABLE_ALGO and the row stays in the catalog as
                # adapter-required. ORDERING: this runs BEFORE resolve_pinout_key.
                if is_24pin_we_vpp_hazard(pin_count, proto_id, flags, pm_idx, variant):
                    _support_status = "adapter-required"
                    # Reason string begins with
                    # "adapter required:" so the host can render it verbatim.
                    # Non-empty adapter note required.
                    _unsupported_reason = (
                        "adapter required: this 24-pin erasable part is filed under "
                        "an EPROM algorithm that puts 12V on pin 21, which is WE on a "
                        "5V EEPROM (hardware-damage path)"
                    )
                    print(
                        f"INFO: including {mfg_name}/{name} as adapter-required — "
                        f"24-pin 5V EEPROM with EPROM-family algo 0x{proto_id:02X} "
                        f"(damage hazard: 12V VPP to socket pin 21 = WE of 28C-family "
                        f"chips; tracked in follow_up 24pin-eeprom-no-handler).",
                        file=sys.stderr,
                    )
                    # Demote to NON_DISPATCHABLE_ALGO so dispatch()
                    # returns ERROR instead of configure_eprom (HARD invariant).
                    proto_id = NON_DISPATCHABLE_ALGO

                _chip_aliases = {
                    a.split("@")[0].strip() for a in name.split(",") if a.strip()
                }

                # --- SYNTHESIZE "COMPLETE" DATA ---

                # Step 1: Resolve pinout key (principled)
                pinout_key = resolve_pinout_key(
                    pin_count,
                    variant,
                    flags,
                    pm_idx=pm_idx,
                    proto_id=proto_id,
                    type_int=type_int,
                    mem_size=mem_size,
                    pin_map_raw=pin_map_raw,
                )

                # Step 2: fail-safe — skip unclassifiable chips entirely.
                # No VPP-asserting dispatch is ever emitted for an uncertain chip.
                # Replaces the old hardcoded 24-pin safety-skip.
                if pinout_key is None:
                    print(
                        f"WARN: skipping {mfg_name}/{name} — unclassifiable pinout "
                        f"(pin_count={pin_count}, pm_idx={pm_idx}, "
                        f"variant_lo=0x{variant & 0xFF:02X}); "
                        f"add override via ~/.firestarter/database.json",
                        file=sys.stderr,
                    )
                    continue

                # classify() REASSIGNS proto_id to its resolved algorithm and
                # discards the original (a promoted 5V-EEPROM arrives as 0x07/0x0B
                # and leaves as 0x0D). The page_size arm needs the chip's OWN
                # upstream protocol_id, so capture it here, before that.
                _upstream_proto_id = proto_id
                _etype, proto_id, pinout_key = classify(
                    type_int, proto_id, pm_idx, flags, pinout_key, mem_size
                )

                _d_vpp_mv = decode_vpp_mv(voltages)
                # A 3V part names its supply in the VPP byte, not in the vcc
                # nibble. A 5V-class value there (4.75, 5.25, 5.5) is ignored.
                _byte_vcc_mv = vpp_byte_vcc_mv(voltages)
                _low_vcc = (
                    _byte_vcc_mv is not None and _byte_vcc_mv < SHIELD_MIN_VCC_MV
                )
                _d_vcc_mv = (
                    _byte_vcc_mv
                    if _low_vcc
                    else VCC_VOLTAGES.get((voltages >> 8) & 0x0F, 5000)
                )
                _d_vdd_mv = VCC_VOLTAGES.get((voltages >> 12) & 0x0F, 5000)
                _d_pulse = interpret_timing(ic.get("pulse_delay"), proto_id)
                # 0 = no page size delivered; the firmware keeps its floor.
                _d_page_size = (
                    raw_page_size
                    if _upstream_proto_id in (0x0D, 0x05)
                    or pinout_key == "DIP24_2816"
                    else 0
                )

                _decoded_view = {
                    "electrical.size_bytes": mem_size,
                    "electrical.pin_count": pin_count,
                    "electrical.vpp_mv": _d_vpp_mv,
                    "electrical.vcc_mv": _d_vcc_mv,
                    "electrical.vdd_mv": _d_vdd_mv,
                    "programming.pulse_duration_us": _d_pulse,
                    "programming.page_size": _d_page_size,
                }
                apply_datasheet_override(
                    _datasheet_overrides,
                    mfg_name,
                    _chip_aliases,
                    _decoded_view,
                    consumed_keys=_consumed_override_keys,
                )
                mem_size = _decoded_view["electrical.size_bytes"]
                pin_count = _decoded_view["electrical.pin_count"]
                _d_vpp_mv = _decoded_view["electrical.vpp_mv"]
                _d_vcc_mv = _decoded_view["electrical.vcc_mv"]
                _d_vdd_mv = _decoded_view["electrical.vdd_mv"]
                _d_pulse = _decoded_view["programming.pulse_duration_us"]
                _d_page_size = _decoded_view["programming.page_size"]

                if _d_vpp_mv > RURP_VPP_CEILING_MV:
                    _support_status = "vpp-exceeds-max"
                    _unsupported_reason = (
                        f"VPP {_d_vpp_mv // 1000}V exceeds programmer max "
                        f"({RURP_VPP_CEILING_MV // 1000}V)"
                    )
                    proto_id = NON_DISPATCHABLE_ALGO
                    _d_pulse = interpret_timing(ic.get("pulse_delay"), proto_id)

                _address_pins = _PINOUTS[pinout_key]["pins"].get("address-bus-pins", [])
                _width = address_width(mem_size)

                # A layout whose CE, OE or address lines sit on the wrong
                # socket pins for the shield's CE/OE drivers cannot be driven
                # in place: resolve_chip refuses it, and the info output says why.
                _misdriven = shield_misdriven_pins(pinout_key, pin_count, _width)
                if _support_status == "supported" and _misdriven:
                    _ce_pin, _oe_pin = SHIELD_CE_OE_PINS[pin_count]
                    _support_status = "adapter-required"
                    _unsupported_reason = (
                        f"adapter required: the shield drives chip pin {_ce_pin} "
                        f"as CE and pin {_oe_pin} as OE, but pin map {pinout_key} "
                        f"needs other functions on pins {_misdriven}. An adapter "
                        f"must move those pins."
                    )

                # A pin map with fewer address lines than the chip's size needs
                # reaches only part of the chip (the 27011 pages the rest in).
                # resolve_chip refuses the row; the status says so too.
                _map_lines = len(_address_pins)
                if _support_status == "supported" and _width > _map_lines:
                    _support_status = "protocol-not-implemented"
                    _unsupported_reason = (
                        f"protocol not implemented: pin map {pinout_key} gives "
                        f"{_map_lines} address lines, which reach {1 << _map_lines} "
                        f"of the chip's {mem_size} bytes. The programmer implements "
                        f"no way to reach the rest."
                    )

                # The 0x10 handler puts 12V on socket pin 1. A 0x10 row whose pin
                # map uses that pin as an address line (A18 on the SST28SF040
                # family) would take 12V on it. resolve_chip refuses the row.
                if (
                    _support_status == "supported"
                    and proto_id == 0x10
                    and intel28f_vpp_conflict_pins(pinout_key, pin_count, _width)
                ):
                    _support_status = "protocol-not-implemented"
                    _unsupported_reason = (
                        f"protocol not implemented: algorithm 0x10 puts 12V on "
                        f"socket pin 1, but pin map {pinout_key} uses chip pin "
                        f"{INTEL_28F_VPP_PIN} as an address line. The programmer "
                        f"refuses every operation on this chip."
                    )

                chip_entry = {
                    # Upstream `name` is a comma-separated alias list where each
                    # alias may carry an @PACKAGE suffix (e.g.,
                    # "AT28C256,AT28C256@SOIC28,AT28C256E,AT28HC256,...").
                    # The previous `name.split("@")[0]` truncated at the FIRST
                    # @, silently losing all aliases that appeared after a
                    # @PACKAGE-suffixed entry. Fix: split on comma first, strip
                    # @-suffix from each piece, dedupe, rejoin. Combined with
                    # database.py's alias-aware get_eprom_config lookup, this
                    # makes `firestarter info <alias>` work for every alias.
                    "part_number": ",".join(
                        dict.fromkeys(
                            a.split("@")[0].strip()
                            for a in name.split(",")
                            if a.split("@")[0].strip()
                        )
                    ),
                    "support_status": _support_status,
                    "electrical": {
                        "type": _etype,
                        "size_bytes": mem_size,
                        "pin_count": pin_count,
                        "vpp_mv": _d_vpp_mv,
                        "vcc_mv": _d_vcc_mv,
                        "vdd_mv": _d_vdd_mv,
                    },
                    "programming": {
                        "algorithm": proto_id,
                        "pulse_duration_us": _d_pulse,
                        "chip_id_check": True if (flags & 0x20) else False,
                        "chip_id_value": ic.get("chip_id"),
                        # flags bit 14 = MP_OFF_PROTECT_BEFORE, bit 15 =
                        # MP_PROTECT_AFTER [upstream src/database.c]. Decoded from
                        # this <ic>'s own attributes, and emitted for EVERY entry
                        # rather than just the 0x0D bucket — a flat attribute
                        # decode, gated on nothing.
                        "protect_off_before": True if (flags & 0x4000) else False,
                        "protect_on_after": True if (flags & 0x8000) else False,
                        "infoic_page_size_raw": raw_page_size,
                        # page_size is keyed on PROVENANCE, not on the part: an
                        # upstream record filed under 0x07/0x0B says nothing about
                        # a 28C page buffer. Reads _upstream_proto_id, captured
                        # before classify() reassigns it — so rows promoted into
                        # 0x0D from another protocol never match, and keep the
                        # firmware's AT28C floor.
                        #
                        # The one exception is DIP24_2816. Its upstream records
                        # carry the real write granularity (1 = byte write, 16 on
                        # X2816B/C and XLE28C16B), and without it the 0x0D
                        # handler's 64-byte floor loads bytes during the write
                        # cycle of a byte-write part, so every write fails.
                        **({"page_size": _d_page_size} if _d_page_size else {}),
                    },
                    "pinout": pinout_key,
                }
                if pm_idx in infoic_maps:
                    _bonded = bonded_chip_pins(infoic_maps[pm_idx], pin_count)
                    # A line inside the chip's address width must be bonded
                    # too: the host drives A0 .. A(width-1).
                    _unbonded = unbonded_function_pins(pinout_key, _bonded) + [
                        p for p in _address_pins[:_width] if p not in _bonded
                    ]
                    if _unbonded:
                        _unbonded_failures.append(
                            f"{mfg_name}/{name}: {pinout_key} uses pins {_unbonded}, "
                            f"which infoic map {pm_idx} leaves unbonded"
                        )
                    _nc_pins = nc_address_pins(pinout_key, _bonded)
                    if _nc_pins:
                        chip_entry["nc_pins"] = _nc_pins
                if _width > len(_address_pins):
                    print(
                        f"WARN: {mfg_name}/{name} needs {_width} address lines; "
                        f"{pinout_key} gives {len(_address_pins)}",
                        file=sys.stderr,
                    )
                if _unsupported_reason:
                    chip_entry["unsupported_reason"] = _unsupported_reason

                # Static-memory parts have ONE supply rail, so the upstream implementation's
                # vcc (read) vs vdd (program) split is meaningless for them and
                # upstream's lower test-rail vcc misreports the real supply. The
                # shield feeds SRAM-class parts a fixed 5V, which is vdd.
                #
                # SRAM only. On UV-EPROM and Flash/EEPROM, vdd is the ELEVATED
                # program rail (~6.5V) and must never be surfaced as operating Vcc.
                #
                # A 3V SRAM-class part (DS1230W, BQ4011LYMA) keeps its VPP-byte
                # VCC: the one rail is 3.3V, and vdd does not say so.
                if _etype == "SRAM":
                    if not _low_vcc:
                        chip_entry["electrical"]["vcc_mv"] = chip_entry["electrical"][
                            "vdd_mv"
                        ]
                    chip_entry["electrical"]["non_volatile"] = sram_non_volatile(
                        _upstream_proto_id, name, read_write_sram_parts
                    )

                # Same category error as the block above, but keyed on the
                # decoded VALUE rather than the type: any chip landing on the
                # TL866's low-margin verify rail is reporting it as an operating
                # supply. Substituting vdd can only ever raise the figure.
                #
                # Do NOT widen this to a type, algorithm or relational key without
                # re-measuring: all three were tried and each drags in sixteen
                # genuinely-5V EEPROMs and sets them to 3.3V — worse than the
                # defect being fixed.
                if chip_entry["electrical"]["vcc_mv"] == _VCC_MARGIN_RAIL_MV:
                    chip_entry["electrical"]["vcc_mv"] = chip_entry["electrical"][
                        "vdd_mv"
                    ]

                # The shield supplies 5V. resolve_chip refuses the row too.
                _vcc_mv = chip_entry["electrical"]["vcc_mv"]
                if (
                    chip_entry["support_status"] == "supported"
                    and _vcc_mv < SHIELD_MIN_VCC_MV
                ):
                    chip_entry["support_status"] = "protocol-not-implemented"
                    chip_entry["unsupported_reason"] = (
                        f"protocol not implemented: the chip's operating VCC is "
                        f"{_vcc_mv / 1000:g}V, but the shield supplies 5V. The "
                        f"programmer refuses every operation on this chip."
                    )

                chips.append(chip_entry)
                total_chips += 1

            if chips:
                complete_db[mfg_name] = chips

    check_all_override_keys_consumed(_datasheet_overrides, _consumed_override_keys)

    # Merge tools/extra_chips.json after the decode loop, before the JSON write.
    # These are real parts absent from infoic.xml entirely (2516, 2532), so they
    # ship first-class rather than needing per-operator database.json edits.
    #
    # Supplement records arrive FULLY SPECIFIED and are deliberately NOT routed
    # through classify() / resolve_pinout_key — they have no infoic.xml fields to
    # decode. The merge does not mutate any wire value.
    supplement_count = 0
    if os.path.exists(EXTRA_CHIPS_FILE):
        with open(EXTRA_CHIPS_FILE) as ef:
            extra_db = json.load(ef)
        for mfg_name, extra_chips in extra_db.items():
            if not isinstance(extra_chips, list):
                continue
            # A supplement row arrives fully specified, so the generator does
            # not set its status. It refuses one that says supported on a
            # pin map the shield cannot drive.
            for extra in extra_chips:
                _extra_pins = extra["electrical"]["pin_count"]
                _misdriven = shield_misdriven_pins(
                    extra["pinout"],
                    _extra_pins,
                    address_width(extra["electrical"]["size_bytes"]),
                )
                if _misdriven and extra.get("support_status") == "supported":
                    raise ValueError(
                        f"{mfg_name}/{extra['part_number']}: supported in "
                        f"{EXTRA_CHIPS_FILE}, but pin map {extra['pinout']} needs "
                        f"other functions on pins {_misdriven}, which the shield "
                        f"drives as CE/OE {SHIELD_CE_OE_PINS[_extra_pins]} -- "
                        f"refusing to write {OUTPUT_FILE}"
                    )
            complete_db.setdefault(mfg_name, []).extend(extra_chips)
            supplement_count += len(extra_chips)
        print(
            f"Supplement: merged {supplement_count} non-upstream chip(s) "
            f"from {EXTRA_CHIPS_FILE} (post-decode)."
        )
    else:
        print(f"Supplement: {EXTRA_CHIPS_FILE} not found — skipping merge.")

    for mfg_name, mfg_chips in complete_db.items():
        for chip in mfg_chips:
            emitted_page_size = chip.get("programming", {}).get("page_size")
            if emitted_page_size is not None and (
                emitted_page_size <= 0
                or emitted_page_size > 512
                or (emitted_page_size & (emitted_page_size - 1))
            ):
                raise ValueError(
                    f"{mfg_name}/{chip.get('part_number')} would emit "
                    f"page_size {emitted_page_size!r}, which is not a power "
                    f"of two in [1, 512] — refusing to write {OUTPUT_FILE}"
                )

    if _unbonded_failures:
        print("ERROR: pin maps that use unbonded pins:", file=sys.stderr)
        for failure in _unbonded_failures:
            print(f"  {failure}", file=sys.stderr)
        sys.exit(1)

    with open(OUTPUT_FILE, "w") as f:
        json.dump(complete_db, f, indent=2, sort_keys=True)

    print(
        f"Done! {total_chips} upstream chips processed "
        f"+ {supplement_count} non-upstream supplement chip(s) "
        f"= {total_chips + supplement_count} total. Saved to {OUTPUT_FILE}"
    )


if __name__ == "__main__":
    main()
