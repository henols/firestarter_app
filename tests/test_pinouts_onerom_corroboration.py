"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Corroborate the hand-maintained pin maps in
firestarter/data/pinouts.json against the One ROM project's chip-types.json.

pinouts.json is an *input* to tools/build_db.py, so unlike chip_database.json
it gets no protection from the generator's decode tests. A wrong pin in one
family silently mis-drives every chip routed to it. The pins of
DIP28_28C256, DIP32_SST39SF040 and DIP24_6116 come from One ROM; nothing
else would notice them regressing.

The comparison snapshot is vendored (tests/golden/onerom_chip_types.json, see
the sibling .PROVENANCE.md). It is NEVER fetched at test time and is never
refreshed automatically: re-pointing it is a deliberate, reviewed change that
must also update EXPECTED_BLOB_SHA below.

Provenance labels, per family:
  corroborating -- pins authored independently of One ROM; agreement is
                   independent confirmation.
  circular      -- pins were authored FROM One ROM. Agreement is a regression
                   guard only and must not be cited as independent confirmation.
  ambiguous     -- authorship source not established; agreement is a guard only.

Every pinouts.json family must be in exactly one of PAIRINGS or
EXPECTED_DIVERGENCES, so a new family cannot slip through a catch-all.
"""

import hashlib
import json
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
_SNAPSHOT = _HERE / "golden" / "onerom_chip_types.json"
_PINOUTS = _HERE.parent / "firestarter" / "data" / "pinouts.json"

# git blob SHA of the vendored snapshot; mirrored in the PROVENANCE file.
EXPECTED_BLOB_SHA = "40ddd6c355232489aa31ea7b249886cee8a27f74"

_FIELDS = (
    "address-bus-pins",
    "data-bus-pins",
    "ce-pin",
    "oe-pin",
    "rw-pin",
    "pgm-pin",
    "vpp-pin",
    "vcc-pin",
    "gnd-pin",
)

# our family -> (One ROM chip type, provenance label)
PAIRINGS = {
    "DIP24_2716": ("2716", "corroborating"),
    "DIP24_2732": ("2732", "corroborating"),
    "DIP28_2764": ("2764", "corroborating"),
    "DIP28_27128": ("27128", "corroborating"),
    "DIP28_27256": ("27256", "corroborating"),
    "DIP28_27512": ("27512", "corroborating"),
    "DIP32_STD": ("27C040", "corroborating"),
    "DIP32_27C020": ("27C020", "corroborating"),
    "DIP32_27C801": ("27C080", "corroborating"),
    "DIP24_2816": ("28C16", "corroborating"),
    # Pins taken from One ROM: circular.
    "DIP24_6116": ("6116", "circular"),
    "DIP28_28C256": ("28C256", "circular"),
    "DIP32_SST39SF040": ("SST39SF040", "circular"),
    "DIP28_28C64": ("28C64", "ambiguous"),
    "DIP28_6264": ("28C64", "ambiguous"),
    # Copied from DIP28_6264; only the static-high pin differs, and that is
    # not a One ROM field.
    "DIP28_NVRAM_8K": ("28C64", "ambiguous"),
}

# our family -> (One ROM chip type or None, reason, exact set of differing fields)
EXPECTED_DIVERGENCES = {
    "DIP24_2532": (
        "2332",
        "One ROM's 2332 is a mask ROM with two configurable chip selects; "
        "our 2532 is an EPROM with CE on pin 20 and VPP on pin 21",
        {"ce-pin", "vpp-pin"},
    ),
    "DIP32_27C301": (
        "27C301",
        "One ROM's 27C301 is the 128 KB part (A16 = pin 24); our family also "
        "serves the 256 KB parts and adds A17 on pin 30",
        {"address-bus-pins"},
    ),
    "DIP32_28C040": (
        "28C512",
        "One ROM's 28C512 is a 16-line part with write on pin 30; ours is the "
        "19-line map with WE on pin 31 (see the pinouts.json comment: One ROM's "
        "own SST39SF040 on the same layout gives 31)",
        {"address-bus-pins", "rw-pin"},
    ),
    "DIP28_27011": (
        None,
        "no One ROM counterpart for the 27011 row",
        set(),
    ),
    "DIP32_28F020": (
        None,
        "no One ROM counterpart for a 28F020 flash",
        set(),
    ),
    "DIP32_28F001BX": (
        None,
        "no One ROM counterpart for a 28F001BX boot-block flash",
        set(),
    ),
    "DIP28_AT29C256": (
        "28C256",
        "the AT29C256 has WE on pin 1 and A14 on pin 27, the reverse of the "
        "28C256 (Memory_Datasheets/08/AT29C256.pdf p.1)",
        {"address-bus-pins", "rw-pin"},
    ),
    "DIP32_29F002": (
        "SST39SF040",
        "pin 1 is /RESET, held high, not A18: the map has 18 address lines",
        {"address-bus-pins"},
    ),
    "DIP32_SRAM": (
        "SST39SF040",
        "One ROM has no 32-pin SRAM. A JEDEC SRAM has WE on pin 29, A14 on pin 3 "
        "and A15 on pin 31; the flash has A14 on 29, A15 on 3 and WE on 31 "
        "(HM628128D.pdf p.3, DS1245Y-AB.pdf p.1)",
        {"address-bus-pins", "rw-pin"},
    ),
    "DIP32_SRAM_CS2": (
        "SST39SF040",
        "the DIP32_SRAM pins with 17 address lines; pin 30 is CS2 or NC and is "
        "held high",
        {"address-bus-pins", "rw-pin"},
    ),
    "DIP32_NVRAM_128K": (
        "SST39SF040",
        "the DIP32_SRAM_CS2 pins; pin 30 is NC or an open-drain output and is "
        "not held high",
        {"address-bus-pins", "rw-pin"},
    ),
}


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _onerom_as_ours(chip):
    """Project a One ROM chip type onto our pins keys."""
    out = {"address-bus-pins": chip["address"], "data-bus-pins": chip["data"]}
    control = chip.get("control", {})
    for src, dst in (("ce", "ce-pin"), ("oe", "oe-pin"), ("write", "rw-pin")):
        if src in control:
            out[dst] = [control[src]["pin"]]
    programming = chip.get("programming", {})
    if "vpp" in programming:
        out["vpp-pin"] = [programming["vpp"]["pin"]]
    if "pgm" in programming:
        # One ROM lists PGM on the CE pin for parts programmed by pulsing CE
        # (27C040/27C080); we model that as no separate pgm-pin.
        if programming["pgm"]["pin"] != control.get("ce", {}).get("pin"):
            out["pgm-pin"] = [programming["pgm"]["pin"]]
    for power in chip.get("power", []):
        key = {"VCC": "vcc-pin", "GND": "gnd-pin"}.get(power["name"])
        if key:
            out[key] = [power["pin"]]
    return out


def _differing_fields(ours, theirs):
    return {f for f in _FIELDS if ours.get(f) != theirs.get(f)}


@pytest.fixture(scope="module")
def pinouts():
    return _load(_PINOUTS)


@pytest.fixture(scope="module")
def onerom():
    return _load(_SNAPSHOT)["chip_types"]


def test_snapshot_sha_pinned():
    data = _SNAPSHOT.read_bytes()
    sha = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    assert sha == EXPECTED_BLOB_SHA, (
        "vendored One ROM snapshot changed; re-pointing it must be a deliberate "
        "reviewed change that also updates EXPECTED_BLOB_SHA, the PROVENANCE "
        "file, and re-checks PAIRINGS / EXPECTED_DIVERGENCES"
    )


def test_every_family_is_classified(pinouts):
    paired = set(PAIRINGS)
    diverging = set(EXPECTED_DIVERGENCES)
    assert not paired & diverging, f"in both tables: {sorted(paired & diverging)}"
    assert set(pinouts) == paired | diverging, (
        f"unclassified: {sorted(set(pinouts) - paired - diverging)}; "
        f"stale: {sorted((paired | diverging) - set(pinouts))}"
    )


def test_snapshot_non_vacuous(onerom):
    assert PAIRINGS
    wanted = {k for k, _ in PAIRINGS.values()}
    wanted |= {k for k, _, _ in EXPECTED_DIVERGENCES.values() if k}
    assert wanted <= set(onerom), sorted(wanted - set(onerom))


@pytest.mark.parametrize("family", sorted(PAIRINGS))
def test_paired_family_matches_onerom(family, pinouts, onerom):
    key, label = PAIRINGS[family]
    ours = pinouts[family]["pins"]
    theirs = _onerom_as_ours(onerom[key])
    diff = _differing_fields(ours, theirs)
    assert not diff, f"{family} [{label}] disagrees with One ROM '{key}': " + "; ".join(
        f"{f}: ours={ours.get(f)} theirs={theirs.get(f)}" for f in sorted(diff)
    )


@pytest.mark.parametrize("family", sorted(EXPECTED_DIVERGENCES))
def test_expected_divergence_still_holds(family, pinouts, onerom):
    key, reason, expected = EXPECTED_DIVERGENCES[family]
    assert reason
    if key is None:
        assert expected == set()
        return
    ours = pinouts[family]["pins"]
    diff = _differing_fields(ours, _onerom_as_ours(onerom[key]))
    assert diff == expected, (
        f"{family} vs One ROM '{key}': documented divergence {sorted(expected)} "
        f"but found {sorted(diff)} -- update the entry or fix the pin map ({reason})"
    )


def test_may_2026_fix_families_guarded(pinouts, onerom):
    """Regression guard for the three families authored from One ROM."""
    for family in ("DIP24_6116", "DIP28_28C256", "DIP32_SST39SF040"):
        assert PAIRINGS[family][1] == "circular"

    sst = pinouts["DIP32_SST39SF040"]["pins"]
    assert 1 in sst["address-bus-pins"] and "vpp-pin" not in sst  # A18, not VPP
    assert sst["rw-pin"] == [31]  # WE, not an address line

    c256 = pinouts["DIP28_28C256"]["pins"]
    assert c256["address-bus-pins"][-1] == 1 and len(c256["address-bus-pins"]) == 15
    assert "vpp-pin" not in c256 and c256["rw-pin"] == [27]

    s6116 = pinouts["DIP24_6116"]["pins"]
    assert s6116["address-bus-pins"][-1] == 19 and s6116["rw-pin"] == [21]
    assert s6116["ce-pin"] == [18] and s6116["oe-pin"] == [20]
