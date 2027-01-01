import json
import os
import re
import sys
import xml.etree.ElementTree as ET

import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from firestarter.protocols import (  # noqa: E402
    EPROM_PROTOCOL_IDS,
    KNOWN_PROTOCOLS,
    PROGRAMMING_VPP_PROTOCOL_IDS,
    SRAM_PROTOCOL_IDS,
)
from firestarter.vpp_display import shows_programming_vpp  # noqa: E402
from firestarter.eprom_rows import ALGORITHMS  # noqa: E402

# 1. CONFIGURATION
# ==========================================
# The latest catalog of the upstream default branch. The [VERIFIED: ... @
# a8efaedc] markers give the revision against which the decode was checked
# (see tools/DECODE-NOTES.md §0).
CHIP_CATALOG_URL = "https://gitlab.com/DavidGriffith/minipro/-/raw/HEAD/infoic.xml"
_DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "firestarter", "data")
OUTPUT_FILE = os.path.join(_DATA_DIR, "chip_database.json")
PINOUT_FILE = os.path.join(_DATA_DIR, "pinouts.json")
# Curated non-upstream chip supplement, merged post-decode (see
# the EXTRA_CHIPS block in main()). Physically-real chips absent from infoic.xml.
EXTRA_CHIPS_FILE = os.path.join(os.path.dirname(__file__), "extra_chips.json")
CHIP_OVERRIDES_FILE = os.path.join(os.path.dirname(__file__), "chip_overrides.json")
# Names that infoic.xml files as the DIP package, but whose own datasheet
# lists its packages and none of them is DIP (see DECODE-NOTES.md §15).
NO_DIP_NAMES_FILE = os.path.join(os.path.dirname(__file__), "no_dip_names.json")
# Datasheet command-cycle addresses of 0x06 rows that do not decode
# 5555h/2AAAh (see apply_command_cycles).
COMMAND_CYCLES_FILE = os.path.join(os.path.dirname(__file__), "command_cycles.json")
# 0x07/0x08 rows whose datasheet programming flow sets MARGIN MODE (see
# apply_margin_mode).
MARGIN_MODE_FILE = os.path.join(os.path.dirname(__file__), "margin_mode.json")
# 0x07/0x08 rows whose datasheet gives the programming algorithm (see
# apply_fast_algorithm).
FAST_ALGORITHM_FILE = os.path.join(os.path.dirname(__file__), "fast_algorithm.json")
# 0x0D rows with software data protection whose datasheet gives the Chip Erase
# with VH on /OE and rates /OE for VH (see apply_oe_chip_erase).
OE_CHIP_ERASE_FILE = os.path.join(os.path.dirname(__file__), "oe_chip_erase.json")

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
    # IDs not in this map:
    # 0x11: IC2_ALG_FWH  — LPC 4-wire serial bus + 3.3V; infeasible on RURP
    # 0x2A: IC2_ALG_GAL16  — GAL16V8 PLD (type=3); no DIP memory chips
    # 0x2C: IC2_ALG_GAL22  — GAL22V10 PLD (type=3); no DIP memory chips
    # 0x2E: IC2_ALG_PIC32X_2 — PIC32 MCU (type=2); no DIP memory chips
    # 0x35: IC2_ALG_ITE  — ITE EC MCU TQFP128 (type=2); no DIP memory chips
    # 0x39: no IC2_ALG constant; no INFOIC2PLUS row uses it
    # 0x3C: not an upstream constant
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

VCC_VOLTAGES = {
    0x00: 5000,
    0x01: 3300,
    0x02: 4000,
    0x03: 4500,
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
# decoded vcc_mv lands on this rail is being misreported.
_VCC_MARGIN_RAIL_MV = VCC_VOLTAGES[0x02]

# A VCC that the low nibble of the VPP byte names below this value is the
# chip's operating VCC (a 3V part); a 5V-class value there is ignored. See
# DECODE-NOTES.md §9.6.
LOW_VCC_DECODE_MV = 4500

# The keys a database row holds. Each is a fact of the chip. A supplement row
# in EXTRA_CHIPS_FILE can carry more (its citation and notes); only these reach
# the database.
FACT_KEYS = ("part_number", "electrical", "programming", "pinout", "nc_pins")

# resolve_pinout_key() below is the only pinout-selection path.

with open(PINOUT_FILE) as _f:
    _PINOUTS = json.load(_f)
VALID_PINOUT_KEYS = set(_PINOUTS)

# Pin-map fields whose pins the row's infoic <maps> entry must bond. vpp-pin is
# exempt: maps 5/7/9/11 omit pin 1, which 28F256-28F020 use for VPP.
_BONDED_PIN_FIELDS = ("ce-pin", "oe-pin", "rw-pin", "pgm-pin", "data-bus-pins")

# 4. PROCESSING FUNCTIONS


def is_24pin_we_vpp_hazard(
    pin_count: int, proto_id: int, flags: int, pm_idx: int, variant: int
) -> bool:
    """True when a 24-pin erasable row under an EPROM algorithm would put 12V on WE (pin 21).

    A 24-pin erasable part filed under an EPROM algorithm (0x07/0x08/0x0B)
    would get 12V VPP on pin 21, which is WE on a 5V EEPROM. Rows on the
    28C-family layout (pm_idx 23, variant_lo 0x10) are exempt: they resolve to
    DIP24_2816 and classify() sends them to 0x0D, which never drives VPP on WE.
    """
    return (
        pin_count == 24
        and proto_id in EPROM_PROTOCOL_IDS
        and bool(flags & 0x10)
        and not (pm_idx == 23 and (variant & 0xFF) == 0x10)
    )


# The type=4 (MP_SRAM) rows split into two groups by protocol_id. These three
# RAM-test protocols carry every plain SRAM, and also the "(TEST)" row of each
# NVRAM. Every other type=4 protocol (0x07, 0x0B, 0x0E, 0x2F) is a read/write
# row, and only parts that keep their data have one: battery-backed NVRAM,
# timekeeper RAM and FRAM. infoic has no flag for this. See DECODE-NOTES.md §12.
_SRAM_RAM_TEST_PROTOCOLS = SRAM_PROTOCOL_IDS - {0x0E}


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


def decode_vpp_mv(voltages):
    """The VPP in mV that the low byte of an infoic `voltages` field selects.

    0xF1 and 0xF2 are whole-byte indices. Every other byte selects through its
    high nibble only, because the low nibble is a VCC index (vpp_byte_vcc_mv).
    """
    vpp_byte = voltages & 0xFF
    if vpp_byte in _VPP_EXACT_LOW_BYTES:
        return VPP_MV[vpp_byte]
    return VPP_MV.get(vpp_byte & 0xF0, 0)


def missing_vpp_warnings(db):
    """The WARN lines for the high-voltage rows of db that have no usable VPP.

    A row is high-voltage when its protocol programs with VPP
    (PROGRAMMING_VPP_PROTOCOL_IDS). Its VPP is usable when the host shows it
    (shows_programming_vpp): the pin map has a vpp-pin and vpp_mv is not 0.
    See DECODE-NOTES.md §14.
    """
    for mfg_name, chips in db.items():
        for chip in chips:
            algorithm = chip["programming"]["algorithm"]
            if algorithm not in PROGRAMMING_VPP_PROTOCOL_IDS:
                continue
            pins = _PINOUTS[chip["pinout"]]["pins"]
            vpp_mv = chip["electrical"].get("vpp_mv")
            if shows_programming_vpp(algorithm, vpp_mv, pins):
                continue
            why = f"its vpp_mv is {vpp_mv}"
            if "vpp-pin" not in pins:
                why += " and its pin map has no vpp-pin"
            yield (
                f"WARN: {mfg_name}/{chip['part_number']}: protocol "
                f"0x{algorithm:02X} programs with VPP, but {why} ({chip['pinout']})"
            )


def _exit_on_failures(heading, failures):
    """Print the failures under heading and stop the build, if there are any."""
    if failures:
        print(f"ERROR: {heading}:", file=sys.stderr)
        for failure in failures:
            print(f"  {failure}", file=sys.stderr)
        sys.exit(1)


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


def sram28_key(mem_size, variant_lo=None):
    """Pin map of a 28-pin JEDEC SRAM/FRAM, chosen by its address width.

    Pin 26 is A13 on a 15-bit (62256) part and CS2 or NC on a 13-bit (6264)
    part, and pin 1 is A14 or NC. infoic gives no other field that tells them
    apart: FM1608 and FM1808 share variant 0x4126 and pin_map 0, and map 0
    carries no connectivity.

    A 13-bit part of variant_lo 0x26 gets DIP28_NVRAM_8K, which does not hold
    pin 26 high: DS1225(RW), BQ4010YMA(RW), FM1608, FM16W08 and M48T59. Pin 26
    is NC on all but the M48T59, where it is the open-drain IRQ/FT output.
    M48T08 (variant_lo 0x2E) has E2 on pin 26 and the
    6264 class (0x00) has CS2 there, so they keep DIP28_6264.
    [VERIFIED: infoic.xml @ a8efaedc — the 13-bit 28-pin pin-map-0 SRAM rows
     are variant_lo 0x00 (6264, W2464, DS1225/BQ4010 TEST), 0x26 (the eight
     rows above) and 0x2E (M48T08 group); M48T59.pdf p.2, p.12]
    """
    if address_width(mem_size) > 13:
        return "DIP28_28C256"
    return "DIP28_NVRAM_8K" if variant_lo == 0x26 else "DIP28_6264"


def sram32_key(mem_size, proto_id=None):
    """Pin map of a 32-pin JEDEC SRAM/NVRAM, chosen by its address width.

    A 32-pin SRAM has WE on pin 29, A14 on pin 3 and A15 on pin 31, not the
    flash pins of DIP32_SST39SF040. Pin 30 is A17 on an 18- or 19-bit part.

    On a part of 17 bits or fewer, a protocol 0x0E row gets DIP32_NVRAM_128K,
    which does not hold pin 30 high: DS1245(RW), BQ4013YMA(RW) and the
    M48T128/M48T129/M48Z128/M48Z129 TIMEKEEPER and ZEROPOWER rows. Pin 30 is
    NC on the DS1245, BQ4013, M48T128Y and M48Z128, the open-drain IRQ/FT
    output on the M48T129Y and the open-drain BL output on the M48Z129Y.
    The other rows (628128, W24010, 61512, W24512 and the (TEST) rows) keep
    DIP32_SRAM_CS2, where pin 30 is CS2 or NC and is held high.
    [VERIFIED: infoic.xml @ a8efaedc — the 17-bit 32-pin pin-map-0 protocol
     0x0E rows are the ones named above; HM628128D.pdf p.3, p.5;
     DS1245Y-AB.pdf p.1; BQ4013.pdf p.1; M48T128Y.pdf Fig. 1; M48Z128.pdf
     p.6; M48T129Y.pdf p.5, p.6; M48Z129Y.pdf p.4]
    """
    if address_width(mem_size) > 17:
        return "DIP32_SRAM"
    return "DIP32_NVRAM_128K" if proto_id == 0x0E else "DIP32_SRAM_CS2"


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
    bonded_pins=None,
):
    """Resolve the firestarter pinout key for a chip.

    A pure function of decoded catalog fields (pin_count, pm_idx, variant_lo,
    type_int, mem_size, proto_id, pin_map_raw) — no per-IC names, no per-family
    tables. pm_idx is the low byte of infoic.xml's pin_map attribute and
    identifies the layout cluster; variant_lo (variant & 0xFF) sub-discriminates
    within it, and the full pin_map_raw splits a cluster that shares both.

    bonded_pins is the set of chip pins that the row's infoic.xml <maps> mask
    bonds (bonded_chip_pins()), or None when the map carries no mask.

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
                key = sram28_key(mem_size, variant_lo)
            elif proto_id == 0x05:
                # AT29C256 / AT29LV256: WE on pin 1 and A14 on pin 27, the
                # reverse of the AT28C256.
                # [VERIFIED: infoic.xml @ a8efaedc — the only 28-pin pin-map-0
                #  protocol 0x05 rows are AT29C256 and AT29LV256;
                #  AT29C256.pdf p.1 DIP Top View]
                key = "DIP28_AT29C256"
            else:
                key = None
        else:
            key = None  # fail-safe

    elif pin_count == 32:
        if pm_idx == 0:
            # SRAM/NVRAM (type=4; proto 0x0E/0x29): JEDEC 32-pin SRAM layout,
            # WE on pin 29 (sram32_key).
            if type_int == 4 or proto_id in {0x0E, 0x27, 0x28, 0x29}:
                key = sram32_key(mem_size, proto_id)
            else:
                key = "DIP32_SST39SF040"
        elif pm_idx in {5, 7, 9, 10, 11, 12, 13}:
            # Mixed flash/EPROM families — proto_id discriminates
            if proto_id in {0x05, 0x06}:
                # 5V flash; no VPP, WE=31. A map that bonds pin 1 on a part
                # with 18 address lines or fewer uses pin 1 as a control
                # input: /RESET, which must be high.
                # The N parts (pin 1 NC) leave pin 1 unbonded.
                # [VERIFIED: infoic.xml @ a8efaedc — the 0x05/0x06 rows of
                #  maps 5/7/9-13 that bond pin 1 below 19 address lines are the
                #  40 variant_lo 0x80 rows (Am29F002B, AT49F001/002, A29001/002,
                #  AS29F002, HY29F002T, M29F002, MBM29F002, MX29F002/022,
                #  W49F002U, EN29F002A); AM29F002B.pdf p.10, AT49F002A.pdf p.4,
                #  W49F002U.pdf p.3]
                if (
                    bonded_pins is not None
                    and 1 in bonded_pins
                    and address_width(mem_size) <= 18
                ):
                    key = "DIP32_29F002"
                else:
                    key = "DIP32_SST39SF040"
            elif proto_id == 0x10 and pm_idx == 13:
                # SST28SF040 / SST28LF040 / SST28VF040 SuperFlash: A18 on pin 1
                # and WE on pin 31, like the 0x06 rows on the same map.
                # [VERIFIED: infoic.xml — pm_idx=13 / proto 0x10 is the SST28
                #  rows only; map 13 bonds chip pins 1 and 31]
                key = "DIP32_SST39SF040"
            elif proto_id == 0x10:
                # Intel 28F command set: VPP on pin 1, WE on pin 31. DIP32_STD
                # has no WE, so it holds pin 31 low through every read.
                # [VERIFIED: infoic.xml — proto 0x10 on maps 5/7/9/10/11/12 is
                #  the 28F256-28F020 family, 18 address lines or fewer]
                key = "DIP32_28F020"
                if pm_idx == 10 and variant_lo in (0x10, 0x11):
                    # 28F001BX boot-block parts (0x10 top, 0x11 bottom):
                    # RP# on pin 30 must be high.
                    # The catalog map leaves pin 30 unbonded, so the bond
                    # mask cannot find it.
                    # [VERIFIED: infoic.xml @ a8efaedc — map 10 / variant_lo
                    #  0x10/0x11 in protocol 0x10 is P28F001BX-T/-B and
                    #  CAT28F001P-T/-B only; 28F001BX.pdf p.7, p.8;
                    #  CAT28F001P.pdf p.7, p.10]
                    key = "DIP32_28F001BX"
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


def classify(type_int, proto_id, pm_idx, flags, pinout_key, mem_size, variant_lo=None):
    """The sole chip-classification path.

    Keyed on the fields the upstream implementation classifies by: `type` (MP_MEMORY=0x01 /
    MP_SRAM=0x04), `protocol_id` (the algorithm/dispatch axis), `pm_idx`
    (layout cluster, also used by resolve_pinout_key) and `flags` (bit 0x10 =
    electrically erasable). The variant HIGH byte is the upstream implementation's T56/T76
    `algo_number` and is NOT an input — see DECODE-NOTES.md §2.

    Returns (etype, algorithm, pinout_key) where:
      - etype is the electrical.type string,
      - algorithm is the firmware-dispatch protocol_id integer,
      - pinout_key is possibly re-routed. Only the type=4 28-pin SRAM/FRAM arm
        re-routes it; every other arm returns it unchanged.

    variant_lo (variant & 0xFF) goes to sram28_key() for that re-route. It is
    the pinout sub-discriminator of DECODE-NOTES.md §1, not a classifier.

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
      5. default → UV-EPROM, algorithm proto_id.

    [upstream constants header MP_SRAM=0x04; database.c variant>>8 = algo_number]
    """
    # 1. SRAM / FRAM / NVRAM class. type=4 (MP_SRAM) is authoritative.
    if type_int == 4 or proto_id in {0x0E, 0x27, 0x28, 0x29}:
        if proto_id in EPROM_PROTOCOL_IDS:
            algorithm = 0x28
            # Pinout re-route for 28-pin SRAM/FRAM that arrived with an
            # EPROM-family proto (FM1608 -> DIP28_6264; FM16W08/1808 ->
            # DIP28_28C256). 24-pin SRAM (FM1208) already resolves to DIP24_6116
            # via resolve_pinout_key (pm_idx=0) — leave it.
            if pinout_key is not None and pinout_key.startswith("DIP28"):
                pinout_key = sram28_key(mem_size, variant_lo)
        else:
            algorithm = proto_id
        return "SRAM", algorithm, pinout_key

    # 2. 5V-EEPROM pinout clusters.
    #    These pinouts have no programming VPP; route to configure_eeprom28c (0x0D).
    #    SCOPE (do NOT broaden):
    #      - DIP24_2816: force 0x0D for any proto (24-pin 28C family).
    #      - DIP28_28C64 / DIP28_28C256 / (a _2764_FAMILY key with flags&0x10):
    #        flip ONLY EPROM-family proto (0x07/0x08/0x0B) chips. Genuine 5V FLASH
    #        on the same DIP28 layout (AT29C256/AT29LV256, proto 0x05) is NOT a 28C
    #        EEPROM — it must keep its Flash algorithm (handled by arm 4 below).
    if pinout_key == "DIP24_2816":
        return "EEPROM", 0x0D, pinout_key
    if proto_id in EPROM_PROTOCOL_IDS and (
        pinout_key in {"DIP28_28C64", "DIP28_28C256"}
        or (pinout_key in _2764_FAMILY and (flags & 0x10))
    ):
        return "EEPROM", 0x0D, pinout_key

    # 3. EPROM-family proto — flags&0x10 distinguishes CMOS EEPROM from UV-EPROM.
    if proto_id in EPROM_PROTOCOL_IDS:
        return ("EEPROM" if (flags & 0x10) else "UV-EPROM"), proto_id, pinout_key

    # 4. Flash families.
    if proto_id in {0x05, 0x06, 0x0D, 0x10}:
        return "Flash/EEPROM", proto_id, pinout_key

    # 5. default.
    return "UV-EPROM", proto_id, pinout_key


def interpret_timing(raw_hex, protocol_id):
    # [VERIFIED: upstream database.c#L866 @ a8efaedc]
    # Raw pulse_delay is microseconds for ALL protocols — no multiplier.
    # Contract: returns an int, always microseconds.
    # `0` means "algorithm-controlled" (protocols that do not consume
    # pulse-delay). An unparseable pulse_delay is fatal, not a silent 0, so
    # that sentinel keeps exactly one meaning.
    try:
        val = int(raw_hex, 16)
    except (TypeError, ValueError):
        # An unparseable pulse_delay is an infoic.xml decode fault. main()
        # stops before the JSON write, so no database with wrong timing is
        # written.
        raise ValueError(
            f"chip with protocol {protocol_id:#04x} has unparseable "
            f"pulse_delay {raw_hex!r} — refusing to default to 0 us"
        ) from None

    if protocol_id in (0x07, 0x08, 0x0B):
        return val

    return 0


_OVERRIDABLE_DECODED_FIELDS = (
    "electrical.type",
    "electrical.size_bytes",
    "electrical.pin_count",
    "electrical.vpp_mv",
    "electrical.vcc_mv",
    "electrical.vdd_mv",
    "programming.pulse_duration_us",
    "programming.page_size",
    "programming.chip_id_value",
)

# classify() chooses between these two types of an EPROM-family row by the
# erasable flag (0x10) alone. A type override may only swap them: SRAM and
# Flash/EEPROM select other build paths and other firmware handlers.
_OVERRIDABLE_TYPES = ("EEPROM", "UV-EPROM")


_ROW_SECTIONS = ("electrical", "programming")


def _row_label(key):
    mfg_name, part_number = key
    return f"{mfg_name}/{part_number}"


def load_rows(path, fields):
    """Load a file of partial chip rows, {MANUFACTURER: [row, ...]}.

    A row has the shape of a chip_database.json row: a part_number and the
    sections it sets. ``fields`` maps each section to the field names it may
    hold; an empty mapping allows a part_number only. Returns
    {(MANUFACTURER, part_number): row}.
    """
    with open(path) as f:
        data = json.load(f)
    name = os.path.basename(path)
    if not isinstance(data, dict):
        raise ValueError(f"{name}: the top level is not an object")
    if list(data) != sorted(data):
        raise ValueError(f"{name}: the manufacturers are not in ascending order")
    rows = {}
    for mfg_name, entries in data.items():
        if not mfg_name or not isinstance(entries, list) or not entries:
            raise ValueError(
                f"{name}: {mfg_name!r} does not hold a non-empty list of rows"
            )
        part_numbers = []
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError(f"{name}: {mfg_name}: row {entry!r} is not an object")
            part_number = entry.get("part_number")
            aliases = part_number.split(",") if isinstance(part_number, str) else []
            if not aliases or not all(aliases) or len(set(aliases)) != len(aliases):
                raise ValueError(
                    f"{name}: {mfg_name}: part_number {part_number!r} is not a "
                    f"comma-separated list of unique names"
                )
            label = f"{name}: {mfg_name}/{part_number}"
            sections = set(entry) - {"part_number"}
            unknown = sections - set(fields)
            if unknown:
                raise ValueError(f"{label}: unknown keys {sorted(unknown)!r}")
            if fields and not sections:
                raise ValueError(f"{label}: the row sets no field")
            for section in sorted(sections):
                values = entry[section]
                if not isinstance(values, dict) or not values:
                    raise ValueError(f"{label}: {section} is not a non-empty object")
                unknown = set(values) - set(fields[section])
                if unknown:
                    raise ValueError(
                        f"{label}: {section} has unknown fields {sorted(unknown)!r}"
                    )
            part_numbers.append(part_number)
            rows[(mfg_name, part_number)] = entry
        if part_numbers != sorted(set(part_numbers)):
            raise ValueError(
                f"{name}: {mfg_name}: the part numbers are not unique and in "
                f"ascending order"
            )
    return rows


def check_all_rows_used(rows, used, path):
    unused = sorted(_row_label(key) for key in set(rows) - set(used))
    if unused:
        raise ValueError(
            f"{os.path.basename(path)}: {unused!r} matched no generated row — "
            f"refusing to write {OUTPUT_FILE}"
        )


def load_chip_overrides(path):
    fields = {}
    for field_path in _OVERRIDABLE_DECODED_FIELDS:
        section, field = field_path.split(".")
        fields.setdefault(section, []).append(field)
    return load_rows(path, fields)


def load_no_dip_names(path):
    rows = load_rows(path, {})
    for key in rows:
        if "," in key[1]:
            raise ValueError(
                f"{os.path.basename(path)}: {_row_label(key)}: give one name per row"
            )
    return rows


def drop_no_dip_names(rows, mfg_name, names, used):
    kept = []
    for alias in names:
        key = (mfg_name, alias)
        if key in rows:
            used.add(key)
        else:
            kept.append(alias)
    return kept


def alias_partitions(overrides, mfg_name, aliases):
    """Split one upstream row's names into the rows that the generator emits.

    An override row whose part_number holds some, but not all, of the names of
    the upstream row is a row of its own. The other names stay together and
    come first; then each split row, in upstream order.
    """
    names = set(aliases)
    splits = []
    for mfg, part_number in overrides:
        part = part_number.split(",")
        if mfg != mfg_name or not set(part) < names:
            continue
        if [a for a in aliases if a in part] != part:
            raise ValueError(
                f"{mfg_name}/{part_number}: the names are not in the order of "
                f"the upstream row {','.join(aliases)}"
            )
        splits.append(part)
    splits.sort(key=lambda part: aliases.index(part[0]))
    taken = [a for part in splits for a in part]
    if len(taken) != len(set(taken)):
        raise ValueError(
            f"{mfg_name}: the override rows {[','.join(p) for p in splits]!r} "
            f"share a name — refusing to emit one name in two rows"
        )
    rest = [a for a in aliases if a not in taken]
    return ([rest] if rest else []) + splits


def apply_override(overrides, mfg_name, part_names, decoded, used, redundant):
    """Write the fields of the override row of a generated row into its decoded view.

    A field whose value the decode already gives changes nothing. It goes into
    ``redundant`` as (row key, field path, value), so that it can be removed.
    """
    key = (mfg_name, ",".join(part_names))
    row = overrides.get(key)
    if row is None:
        return decoded
    used.add(key)
    label = _row_label(key)
    for section in _ROW_SECTIONS:
        for field, value in row.get(section, {}).items():
            field_path = f"{section}.{field}"
            if field_path not in decoded:
                raise ValueError(
                    f"{label}: {field_path!r} is not one of the overridable "
                    f"fields {list(_OVERRIDABLE_DECODED_FIELDS)!r}"
                )
            live = decoded[field_path]
            if type(value) is not type(live):
                raise ValueError(
                    f"{label}: {field_path!r} value {value!r} "
                    f"({type(value).__name__}) does not have the type of the "
                    f"decoded value {live!r} ({type(live).__name__}) — refusing "
                    f"to coerce"
                )
            if value == live:
                redundant.append((key, field_path, value))
                continue
            if field_path == "electrical.type" and not (
                live in _OVERRIDABLE_TYPES and value in _OVERRIDABLE_TYPES
            ):
                raise ValueError(
                    f"{label}: 'electrical.type' {live!r} -> {value!r} is not "
                    f"between {list(_OVERRIDABLE_TYPES)!r} — refusing to move a "
                    f"row to another build path"
                )
            decoded[field_path] = value
    return decoded


def check_split_or_matched(split_keys, matched_keys):
    both = sorted(_row_label(key) for key in split_keys & matched_keys)
    if both:
        raise ValueError(
            f"{os.path.basename(CHIP_OVERRIDES_FILE)}: {both!r} name a whole "
            f"upstream row and also part of another — refusing to choose one"
        )


def report_redundant_overrides(redundant):
    """Print each override field that the decode already gives."""
    for key, field_path, value in sorted(set(redundant)):
        print(
            f"REDUNDANT: {_row_label(key)}: {field_path} {value!r} is the decoded "
            f"value. Remove it from {os.path.basename(CHIP_OVERRIDES_FILE)}.",
            file=sys.stderr,
        )


# The only command-cycle address pair that the firmware sends besides the
# protocol default 5555h/2AAAh (FLAG_UNLOCK_555).
UNLOCK_555_ADDRESSES = [0x555, 0x2AA]
COMMAND_CYCLES_PROTOCOL = 0x06


def load_command_cycles(path):
    rows = load_rows(path, {"programming": ["unlock_addresses"]})
    for key, row in rows.items():
        value = row["programming"]["unlock_addresses"]
        if value != UNLOCK_555_ADDRESSES or any(type(a) is not int for a in value):
            raise ValueError(
                f"{os.path.basename(path)}: {_row_label(key)}: unlock_addresses "
                f"{value!r} is not {UNLOCK_555_ADDRESSES!r}, the only pair the "
                f"firmware can send besides its default"
            )
    return rows


def apply_command_cycles(cycles, mfg_name, part_names, programming, used):
    """Set programming.unlock_addresses on a row that a command-cycle row names.

    A row that no entry names gets no field: the firmware then sends the
    protocol default 5555h/2AAAh.
    """
    key = (mfg_name, ",".join(part_names))
    row = cycles.get(key)
    if row is None:
        return
    if programming["algorithm"] != COMMAND_CYCLES_PROTOCOL:
        raise ValueError(
            f"{_row_label(key)}: row has algorithm {programming['algorithm']:#04x}, "
            f"but command-cycle addresses apply to protocol "
            f"{COMMAND_CYCLES_PROTOCOL:#04x} only — refusing to apply it"
        )
    used.add(key)
    programming["unlock_addresses"] = list(row["programming"]["unlock_addresses"])


# Protocols whose write path sets and resets MARGIN MODE (FLAG_MARGIN_MODE).
MARGIN_MODE_PROTOCOLS = (0x07, 0x08)


# The chip-ID manufacturer code of ST (SGS-THOMSON). The ST datasheets give
# two programming flows: one sets and resets MARGIN MODE, the other activates
# it automatically. The catalog does not tell them apart, so margin_mode.json
# holds the datasheet value of each protocol 0x07/0x08 row with this code.
MARGIN_MODE_DECISION_MANUFACTURER_ID = 0x20


def load_margin_mode(path):
    rows = load_rows(path, {"programming": ["margin_mode"]})
    for key, row in rows.items():
        if type(row["programming"]["margin_mode"]) is not bool:
            raise ValueError(
                f"{os.path.basename(path)}: {_row_label(key)}: margin_mode is "
                f"not true or false"
            )
    return rows


def needs_margin_mode_decision(programming):
    """True for a protocol 0x07/0x08 row whose chip ID names ST."""
    if programming["algorithm"] not in MARGIN_MODE_PROTOCOLS:
        return False
    chip_id = programming.get("chip_id_value")
    if not chip_id:
        return False
    return (int(chip_id, 16) >> 8) & 0xFF == MARGIN_MODE_DECISION_MANUFACTURER_ID


def apply_margin_mode(entries, mfg_name, part_names, programming, used):
    """Set programming.margin_mode on a row that a MARGIN MODE row names.

    The programming flow of such a part sets MARGIN MODE before the first
    program pulse and resets it after the last. A row whose MARGIN MODE row
    is false gets no field.
    """
    key = (mfg_name, ",".join(part_names))
    if key not in entries:
        return
    if programming["algorithm"] not in MARGIN_MODE_PROTOCOLS:
        raise ValueError(
            f"{_row_label(key)}: row has algorithm {programming['algorithm']:#04x}, "
            f"but MARGIN MODE applies to protocols 0x07 and 0x08 only — "
            f"refusing to apply it"
        )
    used.add(key)
    if entries[key]["programming"]["margin_mode"]:
        programming["margin_mode"] = True


def check_margin_mode_decided(db, entries, path):
    """Stop when a row of ``db`` needs a MARGIN MODE decision
    (needs_margin_mode_decision) and ``entries`` has no row for it."""
    undecided = [
        (mfg_name, chip["part_number"])
        for mfg_name, chips in db.items()
        for chip in chips
        if needs_margin_mode_decision(chip["programming"])
        and (mfg_name, chip["part_number"]) not in entries
    ]
    if undecided:
        raise ValueError(
            f"{os.path.basename(path)}: {sorted(_row_label(k) for k in undecided)!r} "
            f"are protocol 0x07/0x08 rows with an ST chip ID "
            f"({MARGIN_MODE_DECISION_MANUFACTURER_ID:#04x}) and no margin_mode "
            f"row. Give each one true or false from the datasheet programming "
            f"flowchart (SET and RESET MARGIN MODE steps) — refusing to write "
            f"{OUTPUT_FILE}"
        )


# Protocols whose write path runs a datasheet algorithm of eprom_rows.ALGORITHMS.
FAST_ALGORITHM_PROTOCOLS = (0x07, 0x08)


def check_fast_algorithm(label, programming):
    """Stop when programming.fast_algorithm is not usable on the row.

    The value must name an algorithm of eprom_rows.ALGORITHMS, and the
    row must be on protocol 0x07 or 0x08.
    """
    name = programming["fast_algorithm"]
    if name not in ALGORITHMS:
        raise ValueError(
            f"{label}: fast_algorithm {name!r} is not one of {sorted(ALGORITHMS)!r}"
        )
    if programming.get("algorithm") not in FAST_ALGORITHM_PROTOCOLS:
        raise ValueError(
            f"{label}: row has algorithm {programming.get('algorithm')!r}, but "
            f"fast_algorithm applies to protocols 0x07 and 0x08 only"
        )


def load_fast_algorithm(path):
    rows = load_rows(path, {"programming": ["fast_algorithm"]})
    for key, row in rows.items():
        name = row["programming"]["fast_algorithm"]
        if name not in ALGORITHMS:
            raise ValueError(
                f"{os.path.basename(path)}: {_row_label(key)}: fast_algorithm "
                f"{name!r} is not one of {sorted(ALGORITHMS)!r}"
            )
    return rows


def apply_fast_algorithm(entries, mfg_name, part_names, programming, used):
    """Set programming.fast_algorithm on a row that a fast-algorithm row names.

    The value names the datasheet pulse algorithm of the part: the pulse
    count and the overprogram pulse (eprom_rows.ALGORITHMS).
    """
    key = (mfg_name, ",".join(part_names))
    if key not in entries:
        return
    programming["fast_algorithm"] = entries[key]["programming"]["fast_algorithm"]
    check_fast_algorithm(_row_label(key), programming)
    used.add(key)


# The protocol of the Chip Erase with VH on /OE.
OE_CHIP_ERASE_PROTOCOL = 0x0D


def check_oe_chip_erase(label, programming):
    """Stop when programming.oe_chip_erase is not usable on the row.

    The value must be true, the row must be on protocol 0x0D with can_erase,
    and the row must have software data protection: a 0x0D row with
    can_erase and without it gets the erase from the catalog facts alone.
    """
    if programming["oe_chip_erase"] is not True:
        raise ValueError(f"{label}: oe_chip_erase must be true")
    if programming.get("algorithm") != OE_CHIP_ERASE_PROTOCOL:
        raise ValueError(
            f"{label}: row has algorithm {programming.get('algorithm')!r}, but "
            f"oe_chip_erase applies to protocol 0x0D only"
        )
    if programming.get("can_erase") is not True:
        raise ValueError(f"{label}: oe_chip_erase needs can_erase")
    if not (
        programming.get("protect_off_before") or programming.get("protect_on_after")
    ):
        raise ValueError(
            f"{label}: row has no software data protection, so the catalog "
            f"facts already give the erase; remove it from oe_chip_erase"
        )


def load_oe_chip_erase(path):
    return load_rows(path, {"programming": ["oe_chip_erase"]})


def apply_oe_chip_erase(entries, mfg_name, part_names, programming, used):
    """Set programming.oe_chip_erase on a row that an oe-chip-erase row names.

    The part has the datasheet Chip Erase (VH on /OE, /CE low, a /WE pulse)
    and rates /OE for VH.
    """
    key = (mfg_name, ",".join(part_names))
    if key not in entries:
        return
    programming["oe_chip_erase"] = entries[key]["programming"]["oe_chip_erase"]
    check_oe_chip_erase(_row_label(key), programming)
    used.add(key)


def main():
    print(f"Downloading the chip catalog: {CHIP_CATALOG_URL}")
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
        # Upstream comments can hold "--", which XML does not allow in a
        # comment. A comment carries no data, so drop each one before parsing.
        root = ET.fromstring(re.sub(rb"<!--.*?-->", b"", r.content, flags=re.S))
    except ET.ParseError as exc:
        print(f"Error parsing chip catalog XML: {exc}", file=sys.stderr)
        sys.exit(1)

    complete_db = {}
    total_chips = 0
    infoic_maps = parse_maps(root)
    read_write_sram_parts = collect_read_write_sram_parts(root)
    _unbonded_failures = []
    _decode_failures = []
    _chip_overrides = load_chip_overrides(CHIP_OVERRIDES_FILE)
    _used_overrides = set()
    _split_overrides = set()
    _matched_overrides = set()
    _redundant_overrides = []
    _no_dip_names = load_no_dip_names(NO_DIP_NAMES_FILE)
    _used_no_dip_names = set()
    _command_cycles = load_command_cycles(COMMAND_CYCLES_FILE)
    _used_command_cycles = set()
    _margin_mode = load_margin_mode(MARGIN_MODE_FILE)
    _used_margin_mode = set()
    _fast_algorithm = load_fast_algorithm(FAST_ALGORITHM_FILE)
    _used_fast_algorithm = set()
    _oe_chip_erase = load_oe_chip_erase(OE_CHIP_ERASE_FILE)
    _used_oe_chip_erase = set()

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

                # Unknown-protocol gate.
                # Unknown-protocol chips (DataFlash 0x04, FWH 0x11, PLCC 0x0A,
                # XICOR 0x34) are WARN-skipped: serial/SMD, non-DIP or
                # unsupported-bus parts that cannot physically run on RURP.
                if proto_id not in KNOWN_PROTOCOLS:
                    print(
                        f"WARN: skipping {name} — unknown protocol_id 0x{proto_id:02X}",
                        file=sys.stderr,
                    )
                    continue
                # DECODE CHECK. A 24-pin erasable part filed upstream under an
                # EPROM algorithm (0x07/0x08/0x0B) would dispatch to
                # configure_eprom, which puts 12V on pin 21, the WE pin of a
                # 24-pin 5V EEPROM. Rows on the 28C-family layout (pm_idx 23,
                # variant_lo 0x10) are exempt: resolve_pinout_key gives them
                # DIP24_2816 and classify() sends them to 0x0D. No other row
                # matches at the pinned revision. A row that matches is a
                # decode error: the build stops, and the database never holds
                # a changed algorithm.
                if is_24pin_we_vpp_hazard(pin_count, proto_id, flags, pm_idx, variant):
                    _decode_failures.append(
                        f"{mfg_name}/{name}: 24-pin erasable part under EPROM "
                        f"algorithm 0x{proto_id:02X} (12V would reach WE on pin 21)"
                    )
                    continue

                # Upstream `name` is a comma-separated alias list where each
                # alias may carry an @PACKAGE suffix (e.g.,
                # "AT28C256,AT28C256@SOIC28,AT28C256E,AT28HC256,...").
                # Split on comma first, strip the @-suffix from each piece and
                # dedupe, so that every alias is kept. With database.py's
                # alias-aware get_eprom_config lookup, `firestarter info
                # <alias>` works for every alias.
                _part_names = list(
                    dict.fromkeys(
                        a.split("@")[0].strip()
                        for a in name.split(",")
                        if a.split("@")[0].strip()
                    )
                )
                _part_names = drop_no_dip_names(
                    _no_dip_names, mfg_name, _part_names, _used_no_dip_names
                )
                if not _part_names:
                    print(
                        f"INFO: skipping {mfg_name}/{name}: each name is in "
                        f"{os.path.basename(NO_DIP_NAMES_FILE)}",
                        file=sys.stderr,
                    )
                    continue
                _row_names = _part_names

                # --- SYNTHESIZE "COMPLETE" DATA ---

                # The chip pins that the row's infoic map bonds, or None when
                # the map has no mask (map 0, the SRAM/NVRAM cluster).
                _bonded = (
                    bonded_chip_pins(infoic_maps[pm_idx], pin_count)
                    if pm_idx in infoic_maps
                    else None
                )

                # Step 1: resolve the pinout key.
                pinout_key = resolve_pinout_key(
                    pin_count,
                    variant,
                    flags,
                    pm_idx=pm_idx,
                    proto_id=proto_id,
                    type_int=type_int,
                    mem_size=mem_size,
                    pin_map_raw=pin_map_raw,
                    bonded_pins=_bonded,
                )

                # Step 2: fail-safe — skip unclassifiable chips entirely.
                # No VPP-asserting dispatch is ever emitted for an uncertain chip.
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
                    type_int,
                    proto_id,
                    pm_idx,
                    flags,
                    pinout_key,
                    mem_size,
                    variant_lo=variant & 0xFF,
                )

                _d_vpp_mv = decode_vpp_mv(voltages)
                # A 3V part names its supply in the VPP byte, not in the vcc
                # nibble. A 5V-class value there (4.75, 5.25, 5.5) is ignored.
                _byte_vcc_mv = vpp_byte_vcc_mv(voltages)
                _low_vcc = (
                    _byte_vcc_mv is not None and _byte_vcc_mv < LOW_VCC_DECODE_MV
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

                _row_decoded = {
                    "electrical.type": _etype,
                    "electrical.size_bytes": mem_size,
                    "electrical.pin_count": pin_count,
                    "electrical.vpp_mv": _d_vpp_mv,
                    "electrical.vcc_mv": _d_vcc_mv,
                    "electrical.vdd_mv": _d_vdd_mv,
                    "programming.pulse_duration_us": _d_pulse,
                    "programming.page_size": _d_page_size,
                    "programming.chip_id_value": ic.get("chip_id"),
                }
                for _part_names in alias_partitions(
                    _chip_overrides, mfg_name, _row_names
                ):
                    _row_key = (mfg_name, ",".join(_part_names))
                    if _row_key in _chip_overrides:
                        if len(_part_names) < len(_row_names):
                            _split_overrides.add(_row_key)
                        else:
                            _matched_overrides.add(_row_key)
                    _decoded_view = dict(_row_decoded)
                    apply_override(
                        _chip_overrides,
                        mfg_name,
                        _part_names,
                        _decoded_view,
                        _used_overrides,
                        _redundant_overrides,
                    )
                    _etype = _decoded_view["electrical.type"]
                    mem_size = _decoded_view["electrical.size_bytes"]
                    pin_count = _decoded_view["electrical.pin_count"]
                    if _bonded is not None:
                        # An override can change pin_count; the bond check below
                        # uses the row's final pin count.
                        _bonded = bonded_chip_pins(infoic_maps[pm_idx], pin_count)
                    _d_vpp_mv = _decoded_view["electrical.vpp_mv"]
                    _d_vcc_mv = _decoded_view["electrical.vcc_mv"]
                    _d_vdd_mv = _decoded_view["electrical.vdd_mv"]
                    _d_pulse = _decoded_view["programming.pulse_duration_us"]
                    _d_page_size = _decoded_view["programming.page_size"]
                    _d_chip_id = _decoded_view["programming.chip_id_value"]

                    _pins = _PINOUTS[pinout_key]["pins"]
                    _address_pins = _pins.get("address-bus-pins", [])
                    _width = address_width(mem_size)

                    chip_entry = {
                        "part_number": ",".join(_part_names),
                        "electrical": {
                            "type": _etype,
                            "size_bytes": mem_size,
                            "pin_count": pin_count,
                            "vcc_mv": _d_vcc_mv,
                            "vdd_mv": _d_vdd_mv,
                        },
                        "programming": {
                            "algorithm": proto_id,
                            "pulse_duration_us": _d_pulse,
                            "chip_id_check": True if (flags & 0x20) else False,
                            # flags bit 0x10: the catalog lists an erase for the
                            # chip. DECODE-NOTES.md §13.1.
                            "can_erase": True if (flags & 0x10) else False,
                            "chip_id_value": _d_chip_id,
                            # flags bit 14 = MP_OFF_PROTECT_BEFORE, bit 15 =
                            # MP_PROTECT_AFTER [upstream src/database.c]. Decoded from
                            # this <ic>'s own attributes and emitted for EVERY entry.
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
                    apply_command_cycles(
                        _command_cycles,
                        mfg_name,
                        _part_names,
                        chip_entry["programming"],
                        _used_command_cycles,
                    )
                    apply_margin_mode(
                        _margin_mode,
                        mfg_name,
                        _part_names,
                        chip_entry["programming"],
                        _used_margin_mode,
                    )
                    apply_fast_algorithm(
                        _fast_algorithm,
                        mfg_name,
                        _part_names,
                        chip_entry["programming"],
                        _used_fast_algorithm,
                    )
                    apply_oe_chip_erase(
                        _oe_chip_erase,
                        mfg_name,
                        _part_names,
                        chip_entry["programming"],
                        _used_oe_chip_erase,
                    )
                    # VPP is a fact of a chip only when its protocol drives a
                    # programming voltage. A row on such a protocol always has
                    # vpp_mv: the decoded value when its pin map has a VPP pin,
                    # else 0 (missing_vpp_warnings then warns). Every other row
                    # decodes VPP index 0x00 (12000), the same value on every 5V
                    # row: it is not a voltage of the chip, so the row has no
                    # vpp_mv. See DECODE-NOTES.md §14.
                    if proto_id in PROGRAMMING_VPP_PROTOCOL_IDS:
                        chip_entry["electrical"]["vpp_mv"] = (
                            _d_vpp_mv if "vpp-pin" in _pins else 0
                        )
                    if _bonded is not None:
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

                    # Keyed on the decoded VALUE, not on the type: any chip that
                    # lands on the TL866's low-margin verify rail reports it as an
                    # operating supply. Substituting vdd can only raise the figure.
                    #
                    # Do NOT widen this to a type, algorithm or relational key: each
                    # of those also selects genuinely-5V EEPROMs and sets them to
                    # 3.3V.
                    if chip_entry["electrical"]["vcc_mv"] == _VCC_MARGIN_RAIL_MV:
                        chip_entry["electrical"]["vcc_mv"] = chip_entry["electrical"][
                            "vdd_mv"
                        ]

                    chips.append(chip_entry)
                    total_chips += 1

            if chips:
                complete_db[mfg_name] = chips

    check_all_rows_used(_chip_overrides, _used_overrides, CHIP_OVERRIDES_FILE)
    check_all_rows_used(_no_dip_names, _used_no_dip_names, NO_DIP_NAMES_FILE)
    check_all_rows_used(_command_cycles, _used_command_cycles, COMMAND_CYCLES_FILE)
    check_all_rows_used(_margin_mode, _used_margin_mode, MARGIN_MODE_FILE)
    check_margin_mode_decided(complete_db, _margin_mode, MARGIN_MODE_FILE)
    check_all_rows_used(_fast_algorithm, _used_fast_algorithm, FAST_ALGORITHM_FILE)
    check_all_rows_used(_oe_chip_erase, _used_oe_chip_erase, OE_CHIP_ERASE_FILE)
    check_split_or_matched(_split_overrides, _matched_overrides)
    report_redundant_overrides(_redundant_overrides)

    # Merge tools/extra_chips.json after the decode loop, before the JSON write.
    # These are real parts that infoic.xml does not list.
    #
    # Supplement records arrive FULLY SPECIFIED and are NOT routed through
    # classify() / resolve_pinout_key — they have no infoic.xml fields to
    # decode. The merge does not mutate any wire value.
    supplement_count = 0
    if os.path.exists(EXTRA_CHIPS_FILE):
        with open(EXTRA_CHIPS_FILE) as ef:
            extra_db = json.load(ef)
        if list(extra_db) != sorted(extra_db):
            raise ValueError(
                f"{os.path.basename(EXTRA_CHIPS_FILE)}: the manufacturers are not "
                f"in ascending order"
            )
        for mfg_name, extra_chips in extra_db.items():
            if not isinstance(extra_chips, list):
                continue
            part_numbers = [extra.get("part_number") for extra in extra_chips]
            if part_numbers != sorted(set(part_numbers)):
                raise ValueError(
                    f"{os.path.basename(EXTRA_CHIPS_FILE)}: {mfg_name}: the part "
                    f"numbers are not unique and in ascending order"
                )
            for extra in extra_chips:
                unknown = sorted(set(extra) - set(FACT_KEYS))
                if unknown:
                    raise ValueError(
                        f"{os.path.basename(EXTRA_CHIPS_FILE)}: {mfg_name}/"
                        f"{extra.get('part_number')}: keys {unknown!r} are not "
                        f"row keys {list(FACT_KEYS)!r}"
                    )
                if "fast_algorithm" in extra.get("programming", {}):
                    check_fast_algorithm(
                        f"{os.path.basename(EXTRA_CHIPS_FILE)}: {mfg_name}/"
                        f"{extra.get('part_number')}",
                        extra["programming"],
                    )
                if "oe_chip_erase" in extra.get("programming", {}):
                    check_oe_chip_erase(
                        f"{os.path.basename(EXTRA_CHIPS_FILE)}: {mfg_name}/"
                        f"{extra.get('part_number')}",
                        extra["programming"],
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

    for warning in missing_vpp_warnings(complete_db):
        print(warning, file=sys.stderr)

    _exit_on_failures("rows that a decode rule rejects", _decode_failures)
    _exit_on_failures("pin maps that use unbonded pins", _unbonded_failures)

    with open(OUTPUT_FILE, "w") as f:
        json.dump(complete_db, f, indent=2, sort_keys=True)

    print(
        f"Done! {total_chips} upstream chips processed "
        f"+ {supplement_count} non-upstream supplement chip(s) "
        f"= {total_chips + supplement_count} total. Saved to {OUTPUT_FILE}"
    )


if __name__ == "__main__":
    main()
