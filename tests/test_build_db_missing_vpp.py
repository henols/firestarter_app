"""
Tests for the generator warning on a high-voltage row with no usable VPP.

A row is high-voltage when its protocol programs with VPP
(PROGRAMMING_VPP_PROTOCOL_IDS). `tools/build_db.py` writes a warning for each
such row whose VPP the host would not show: its pin map has no vpp-pin, or its
vpp_mv is 0 or missing. See tools/DECODE-NOTES.md §14.
"""

import json
from pathlib import Path

from firestarter.protocols import PROGRAMMING_VPP_PROTOCOL_IDS
from tools import build_db

_DATA = Path(__file__).resolve().parent.parent / "firestarter" / "data"


def _row(algorithm, pinout, vpp_mv=None):
    electrical = {} if vpp_mv is None else {"vpp_mv": vpp_mv}
    return {
        "part_number": "TEST",
        "programming": {"algorithm": algorithm},
        "pinout": pinout,
        "electrical": electrical,
    }


def _warnings(*rows):
    return list(build_db.missing_vpp_warnings({"MFG": list(rows)}))


def test_vpp_protocol_without_vpp_pin_is_flagged():
    (warning,) = _warnings(_row(0x10, "DIP32_SST39SF040", 0))
    assert warning.startswith("WARN: MFG/TEST: protocol 0x10 programs with VPP")
    assert "no vpp-pin" in warning


def test_vpp_protocol_with_vpp_0_or_missing_is_flagged():
    assert len(_warnings(_row(0x07, "DIP28_2764", 0))) == 1
    assert len(_warnings(_row(0x07, "DIP28_2764"))) == 1


def test_vpp_protocol_with_vpp_is_not_flagged():
    for proto in PROGRAMMING_VPP_PROTOCOL_IDS:
        assert _warnings(_row(proto, "DIP28_2764", 12500)) == []


def test_protocol_without_vpp_is_not_flagged():
    for proto in (0x05, 0x06, 0x0D, 0x0E, 0x27, 0x28, 0x29):
        assert _warnings(_row(proto, "DIP28_28C256")) == []


def test_flagged_rows_are_the_vpp_rows_with_vpp_mv_0():
    db = json.loads((_DATA / "chip_database.json").read_text(encoding="utf-8"))
    flagged = {line.split(": ")[1] for line in build_db.missing_vpp_warnings(db)}
    expected = {
        f"{mfg}/{row['part_number']}"
        for mfg, rows in db.items()
        for row in rows
        if row["programming"]["algorithm"] in PROGRAMMING_VPP_PROTOCOL_IDS
        and not row["electrical"].get("vpp_mv")
    }
    assert flagged == expected
    assert expected
