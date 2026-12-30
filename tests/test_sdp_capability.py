"""SDP is refused unless the chip is known to have it.

SDP capability is a fact of the chip: `programming.protect_on_after` (infoic.xml
flags bit 15). test_sdp_db_invariant.py compares the predicate with that field
on every row. The tests here cover the refusals: an unknown entry, an entry
that comes from a local override, every DIP24_2816 row, and a wrong protocol.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from firestarter import sdp_capability as sdp
from firestarter.chip_resolver import resolve_chip
from firestarter.database import EpromDatabase

# Absolute path to the firestarter_app directory (independent of cwd).
_FA_DIR = Path(__file__).parent.parent
_DB_FILE = _FA_DIR / "firestarter" / "data" / "chip_database.json"

# Upstream protocol_id / firmware dispatch key for configure_eeprom28c (0x0D).
_ALGORITHM_0X0D = 13


# Shared helper -- copied in shape from test_sdp_db_invariant.py's
# _select_0x0d_chips, self-contained per that module's own convention.


def _select_0x0d_chips(db: dict) -> list[tuple[str, dict]]:
    """Select every (manufacturer, chip) pair with programming.algorithm == 13.

    The DB shape is {manufacturer: [chip, ...]}, and the fields live in a
    nested "programming" object. A top-level scan on db (rather than this
    nested per-chip access) finds nothing and would make every downstream
    assertion pass vacuously.
    """
    selected = []
    for _mfr, chips in db.items():
        for chip in chips:
            if chip["programming"]["algorithm"] == _ALGORITHM_0X0D:
                selected.append((_mfr, chip))
    return selected


# Leg 1: partition covers exactly the 84 algorithm==13 entries


# Leg 2: predicate agrees with the derived partition on all 84 entries


# Leg 3: synthetic unknown 0x0D entry is refused, non-vacuously


def test_synthetic_unknown_0x0d_entry_is_refused_non_vacuous() -> None:
    synthetic_db = {
        "SYNTHETIC_MFR": [
            {
                "part_number": "SYNTHETIC_0X0D_VIOLATION",
                "programming": {"algorithm": _ALGORITHM_0X0D},
            }
        ]
    }
    selected = _select_0x0d_chips(synthetic_db)
    assert len(selected) == 1, "Synthetic fixture setup error: expected 1 selected chip"

    _mfr, chip = selected[0]
    entry = {
        "name": chip["part_number"],
        "protocol-id": chip["programming"]["algorithm"],
        "protect-on-after": chip["programming"].get("protect_on_after"),
    }
    allowed, reason = sdp.sdp_capability_for_entry(entry, chip["part_number"])
    assert not allowed and sdp.REASON_NOT_CAPABLE in reason, reason


# Leg 4: all 19 DIP24_2816 parts are refused


def test_all_dip24_2816_parts_are_refused() -> None:
    """The highest-harm group, refused wholesale as a *derived* fact:
    infoic.xml flags bit 15 is 0 on every one of these 19 entries, not a
    curated judgement call."""
    db = json.loads(_DB_FILE.read_text(encoding="utf-8"))
    selected = _select_0x0d_chips(db)

    dip24_2816 = [
        (mfr, chip) for mfr, chip in selected if chip.get("pinout") == "DIP24_2816"
    ]
    assert dip24_2816

    offenders = []
    for mfr, chip in dip24_2816:
        part_number = chip.get("part_number", "?")
        entry = {
            "name": part_number,
            "protocol-id": chip["programming"]["algorithm"],
            "protect-on-after": chip["programming"].get("protect_on_after"),
        }
        allowed, reason = sdp.sdp_capability_for_entry(entry, part_number)
        if allowed or sdp.REASON_NOT_CAPABLE not in reason:
            offenders.append(
                f"{mfr}/{part_number}: allowed={allowed} reason={reason!r}"
            )

    assert not offenders, (
        "every DIP24_2816 algorithm==13 part must be refused with "
        "REASON_NOT_CAPABLE. Offenders:\n" + "\n".join(offenders)
    )


# Leg 5: both FRAM parts are refused


# Leg 6: all 19 DIP24_2816 parts are refused by capability


# Leg 7: structural invariants -- consequences of the derivation, not its rule


# Leg 8: the predicate is name-keyed; a programmer dict is rejected


def test_predicate_is_name_keyed_and_a_programmer_dict_is_rejected() -> None:
    """Pins the real shape of resolve_chip()'s output: neither protocol-id,
    name nor electrical-type survive convert_to_programmer. A dict-keyed
    sdp_capability would silently read those absent keys as a default;
    this predicate is name-keyed instead and raises rather than defaulting
    when handed the wrong shape."""
    real_db = EpromDatabase(skip_local_override=True)
    programmer_dict = resolve_chip("at28c256", db=real_db)

    assert "protocol-id" not in programmer_dict, (
        "resolve_chip()'s programmer dict must not carry 'protocol-id' -- "
        f"got keys {sorted(programmer_dict)}."
    )
    assert "name" not in programmer_dict, (
        "resolve_chip()'s programmer dict must not carry 'name' -- "
        f"got keys {sorted(programmer_dict)}."
    )
    assert "electrical-type" not in programmer_dict, (
        "resolve_chip()'s programmer dict must not carry 'electrical-type' -- "
        f"got keys {sorted(programmer_dict)}."
    )

    allowed, _reason = sdp.sdp_capability("at28c256", real_db)
    assert allowed is True, "sdp_capability must be name-keyed and not need the dict"

    with pytest.raises(KeyError):
        sdp.sdp_capability_for_entry(programmer_dict, "at28c256")


# Leg 9: fail-closed on the one path CI cannot see -- a local database.json
# override reaching the live DB at runtime.


def test_local_override_0x0d_entry_is_refused_at_runtime(tmp_path) -> None:
    """~/.firestarter/database.json merges into the live DB in
    `EpromDatabase` and CI never sees it, so the fail-closed
    property has to be a *runtime* property of production code -- a CI-only
    gate would not see the one path where a wrong answer reaches real
    silicon. Isolates the config dir via the same
    patch("firestarter.config.DATABASE_FILE", ...) idiom test_config.py
    uses (test_get_local_database_returns_parsed_json); never writes
    to the operator's real home directory."""
    synthetic_part_number = "ZZFAKE0X0DLOCALOVERRIDE99"
    db_path = tmp_path / "local_database.json"
    db_path.write_text(
        json.dumps(
            {
                "SYNTHETIC_LOCAL_MFR_120_05": [
                    {
                        "part_number": synthetic_part_number,
                        "electrical": {"vcc_mv": 5000, "vpp_mv": 0},
                        "programming": {
                            "algorithm": _ALGORITHM_0X0D,
                            "pulse_duration_us": 0,
                        },
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    # Point PIN_MAP_FILE at a path that does not exist so no local pin-map
    # override -- real or otherwise -- is read during this test.
    missing_pin_map_path = tmp_path / "no-pin-maps.json"

    with (
        patch("firestarter.config.DATABASE_FILE", str(db_path)),
        patch("firestarter.config.PIN_MAP_FILE", str(missing_pin_map_path)),
    ):
        # skip_local_override defaults False -- exercises the real merge seam.
        db = EpromDatabase()

    allowed, reason = sdp.sdp_capability(synthetic_part_number, db)
    assert not allowed, (
        f"a synthetic local-override algorithm==13 entry must be "
        f"refused, got allowed={allowed} reason={reason!r}."
    )
    assert sdp.REASON_NOT_CAPABLE in reason


# Leg 10: the M8720 wrong-protocol reason, pinned directly against the live
# `sdp_capability()` name-keyed wrapper. No report field carries this
# reason, so it is asserted on `sdp_capability()` itself.


def test_m8720_wrong_protocol_reason_is_stable_and_pinned() -> None:
    """M8720 (protocol 0x08, not 0x0D) is the fixture chip
    `tests/test_dev_test_cmd.py` names `_CHIP_NO_ID` and relies on
    throughout its REFUSE-chip / SDP-leg NA-path coverage. This pins
    `sdp_capability("M8720", db)`'s own live return value directly: REFUSE,
    with a reason that names both the chip and `REASON_WRONG_PROTOCOL` and
    states the observed (non-0x0D) protocol -- so a wording edit to
    `sdp_capability_for_entry`'s wrong-protocol branch is caught here, at
    its actual source."""
    real_db = EpromDatabase(skip_local_override=True)
    allowed, reason = sdp.sdp_capability("M8720", real_db)

    assert allowed is False, f"fixture setup error: M8720 is not REFUSE: {reason!r}"
    assert reason == (
        "M8720: SDP lock/unlock applies only to protocol 0x0D parallel "
        "EEPROMs (observed protocol 0x08)"
    ), reason
    assert sdp.REASON_WRONG_PROTOCOL in reason
