"""
Tests for the generator warning on a high-voltage row with no VPP.

A row is high-voltage when its protocol programs with VPP
(PROGRAMMING_VPP_PROTOCOL_IDS). `tools/build_db.py` writes a warning for each
such row that has no vpp_mv or a vpp_mv of 0. See tools/DECODE-NOTES.md §14.
"""

import json
from pathlib import Path

from firestarter.protocols import PROGRAMMING_VPP_PROTOCOL_IDS
from tools import build_db

_DATA = Path(__file__).resolve().parent.parent / "firestarter" / "data"
_WITH_VPP_PIN = {"vpp-pin": 1, "address-bus-pins": []}
_NO_VPP_PIN = {"address-bus-pins": []}


def test_vpp_protocol_without_vpp_pin_is_flagged():
    reason = build_db.missing_vpp_reason(0x10, _NO_VPP_PIN, 12000)
    assert reason is not None
    assert "vpp-pin" in reason


def test_vpp_protocol_with_vpp_0_is_flagged():
    assert build_db.missing_vpp_reason(0x07, _WITH_VPP_PIN, 0) == "its VPP is 0"
    assert build_db.missing_vpp_reason(0x0B, _WITH_VPP_PIN, None) == "its VPP is 0"


def test_vpp_protocol_with_vpp_is_not_flagged():
    for proto in PROGRAMMING_VPP_PROTOCOL_IDS:
        assert build_db.missing_vpp_reason(proto, _WITH_VPP_PIN, 12500) is None


def test_protocol_without_vpp_is_not_flagged():
    for proto in (0x05, 0x06, 0x0D, 0x0E, 0x27, 0x28, 0x29):
        assert build_db.missing_vpp_reason(proto, _NO_VPP_PIN, None) is None


def test_flagged_rows_are_the_vpp_rows_without_vpp_mv():
    db = json.loads((_DATA / "chip_database.json").read_text(encoding="utf-8"))
    pinouts = json.loads((_DATA / "pinouts.json").read_text(encoding="utf-8"))
    for rows in db.values():
        for row in rows:
            algorithm = row["programming"]["algorithm"]
            vpp_mv = row["electrical"].get("vpp_mv")
            reason = build_db.missing_vpp_reason(
                algorithm, pinouts[row["pinout"]]["pins"], vpp_mv
            )
            expected = algorithm in PROGRAMMING_VPP_PROTOCOL_IDS and not vpp_mv
            assert (reason is not None) == expected, row["part_number"]
