"""The identity gate and the SDP partition of the `0x0D` rows.

The tests read chip_database.json directly, not through EpromDatabase. Each
`0x0D` row has `chip_id_check` false and a zero `chip_id_value`, so the firmware
never takes its identity branch. `sdp_capability_for_entry` allows SDP exactly
on the rows whose `protect_on_after` is true.
"""

import json
from pathlib import Path

from firestarter.sdp_capability import sdp_capability_for_entry

# Absolute path to the firestarter_app directory (independent of cwd)
_FA_DIR = Path(__file__).parent.parent
_DB_FILE = _FA_DIR / "firestarter" / "data" / "chip_database.json"

# Upstream protocol_id / firmware dispatch key for configure_eeprom28c (0x0D).
_ALGORITHM_0X0D = 13

# Shared helpers -- both the real-DB tests and the non-vacuity tests call
# these, so the non-vacuity legs exercise the same code the real tests do.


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


def _assert_chip_id_check_false(selected: list[tuple[str, dict]]) -> None:
    """Raise AssertionError naming every offending chip if any selected
    entry's programming.chip_id_check is not exactly False."""
    offenders = [
        f"{mfr}/{chip.get('part_number', '?')}"
        for mfr, chip in selected
        if chip["programming"]["chip_id_check"] is not False
    ]
    assert not offenders, (
        "every algorithm==13 (0x0D) chip must carry "
        "chip_id_check: false -- the identity gate must be provably dead "
        f"across the whole 0x0D bucket. Offending chips: {offenders}"
    )


def _partition_0x0d(db: dict) -> tuple[list[str], list[str]]:
    """Partition every algorithm==13 (0x0D) chip in `db` into ALLOW/REFUSE
    lists of `"MANUFACTURER/PART_NUMBER"` keys, using the production
    predicate `sdp_capability_for_entry` -- never a reimplementation.

    Key is manufacturer-qualified, not part-number-only: three ALLOW part
    numbers are duplicated across manufacturers in the shipped DB --
    `M28010`, `M28C64,M28C64A` and `M28C64-xxW` each appear under both
    `SGS-THOMSON` and `ST` -- so a part-number-only key would collide and
    silently lose entries.

    Bridges the DB-file shape to the predicate's shape: `chip_database.json`
    carries `part_number` and `programming.algorithm`; `sdp_capability_for_entry`
    reads `name` and `protocol-id`. This module reads the shipped JSON
    directly rather than through `EpromDatabase` (see the module docstring),
    so the synthesis below is the bridge -- and it is faithful:
    `EpromDatabase.get_eprom("AT28C256")` returns `name` equal to the raw
    `part_number` string and `protocol-id` equal to `programming.algorithm`,
    so the synthesized entry matches the production path for both fields
    the predicate reads.

    Both returned lists are sorted.
    """
    selected = _select_0x0d_chips(db)
    allow: list[str] = []
    refuse: list[str] = []
    for mfr, chip in selected:
        part_number = chip["part_number"]
        entry = {
            "protocol-id": chip["programming"]["algorithm"],
            "protect-on-after": chip["programming"].get("protect_on_after"),
            "name": part_number,
        }
        allowed, _reason = sdp_capability_for_entry(entry, part_number)
        key = f"{mfr}/{part_number}"
        (allow if allowed else refuse).append(key)
    return sorted(allow), sorted(refuse)


# Test 1: the selector reaches real entries


def test_0x0d_selector_reaches_database_entries() -> None:
    """Tests 2 and 3 check every selected entry; an empty selection would
    let them pass vacuously."""
    db = json.loads(_DB_FILE.read_text(encoding="utf-8"))
    assert _select_0x0d_chips(db), "no chip_database.json entry has algorithm 13"


# Test 2: per-element chip_id_check invariant


def test_all_0x0d_chips_have_chip_id_check_false() -> None:
    """Every algorithm==13 entry has chip_id_check is False.

    Identity comparison (is False), not merely falsy -- a missing key or a
    None value must not silently satisfy this check.
    """
    db = json.loads(_DB_FILE.read_text(encoding="utf-8"))
    selected = _select_0x0d_chips(db)
    _assert_chip_id_check_false(selected)


# Test 3: companion fact -- the field that actually gates firmware behaviour


def test_all_0x0d_chips_have_chip_id_value_zero_sentinel() -> None:
    """Pin the companion fact that makes the identity gate provably dead
    rather than merely disabled.

    Firmware (eeprom_28c.cpp:eeprom28c_write_init) only enters the identity
    branch when handle->chip_id > 0; chip_id_check: false alone doesn't
    prove that condition is unreachable for the 0x0D bucket -- this pins the
    zero sentinel that makes it so.
    """
    db = json.loads(_DB_FILE.read_text(encoding="utf-8"))
    selected = _select_0x0d_chips(db)
    offenders = [
        f"{mfr}/{chip.get('part_number', '?')}"
        for mfr, chip in selected
        if chip["programming"]["chip_id_value"] != "0x00000000"
    ]
    assert not offenders, (
        "every algorithm==13 (0x0D) chip must carry "
        "chip_id_value: '0x00000000' -- firmware only skips the identity "
        "branch when handle->chip_id > 0 (eeprom_28c.cpp:eeprom28c_write_init). "
        f"Offending chips: {offenders}"
    )


def test_sdp_partition_covers_the_whole_0x0d_bucket() -> None:
    """ALLOW and REFUSE are both non-empty and sum back to the 0x0D bucket
    -- a divergence means `_partition_0x0d` dropped an entry. Which chip
    sits on which side is test 4's element-wise check.
    """
    db = json.loads(_DB_FILE.read_text(encoding="utf-8"))
    allow, refuse = _partition_0x0d(db)
    assert allow, "the ALLOW partition is empty"
    assert refuse, "the REFUSE partition is empty"
    assert len(allow) + len(refuse) == len(_select_0x0d_chips(db)), (
        "ALLOW + REFUSE does not sum back to the 0x0D bucket -- "
        "_partition_0x0d dropped an entry."
    )


def _partition_from_protect_on_after_field(db: dict) -> tuple[list[str], list[str]]:
    """Partition every algorithm==13 (0x0D) chip into ALLOW/REFUSE lists of
    `"MFR/PART_NUMBER"` keys, reading `chip["programming"]["protect_on_after"]`
    directly -- never calling `sdp_capability_for_entry`.

    This mirrors `_partition_0x0d`'s selection and key convention exactly,
    but the ALLOW/REFUSE decision comes from the committed, infoic.xml-decoded
    DB field rather than the production predicate, making this an
    independent second measurement of the same partition.

    No `.get()` default: a chip missing `protect_on_after` must raise
    `KeyError` rather than silently reading as REFUSE, so a regeneration
    that drops the field fails loudly instead of quietly narrowing the
    measured ALLOW set.

    Both returned lists are sorted.
    """
    selected = _select_0x0d_chips(db)
    allow: list[str] = []
    refuse: list[str] = []
    for mfr, chip in selected:
        part_number = chip["part_number"]
        protect_on_after = chip["programming"]["protect_on_after"]
        key = f"{mfr}/{part_number}"
        (allow if protect_on_after else refuse).append(key)
    return sorted(allow), sorted(refuse)


def _assert_two_partitions_match(
    allow_a: list[str], allow_b: list[str], label_a: str, label_b: str
) -> None:
    """Raise AssertionError naming both directions of the symmetric
    difference between two MEASURED ALLOW partitions (neither one a
    "committed literal" -- a generalization of
    `_assert_partition_matches_committed` for comparing two independently
    measured sources against each other rather than against a snapshot).
    """
    set_a = set(allow_a)
    set_b = set(allow_b)
    only_in_a = sorted(set_a - set_b)
    only_in_b = sorted(set_b - set_a)
    offenders = only_in_a or only_in_b
    assert not offenders, (
        f"the '{label_a}' and '{label_b}' ALLOW partitions "
        f"disagree. Only in '{label_a}': {only_in_a}. Only in '{label_b}': "
        f"{only_in_b}."
    )


def test_sdp_partition_matches_infoic_derived_field_element_wise() -> None:
    """The production transcription (`_partition_0x0d`, through
    `sdp_capability_for_entry`) must equal, element-wise, the partition
    derived directly from chip_database.json's own `protect_on_after` field
    -- an infoic.xml-derived source, not a hand-curated snapshot.
    """
    db = json.loads(_DB_FILE.read_text(encoding="utf-8"))
    allow_transcription, refuse_transcription = _partition_0x0d(db)
    allow_field, refuse_field = _partition_from_protect_on_after_field(db)

    _assert_two_partitions_match(
        allow_transcription,
        allow_field,
        "sdp_capability_for_entry predicate",
        "protect_on_after field",
    )

    bucket = len(_select_0x0d_chips(db))
    for label, allow, refuse in (
        (
            "sdp_capability_for_entry predicate",
            allow_transcription,
            refuse_transcription,
        ),
        ("protect_on_after field", allow_field, refuse_field),
    ):
        assert len(allow) + len(refuse) == bucket, (
            f"'{label}' ALLOW+REFUSE does not sum to the {bucket}-entry 0x0D bucket."
        )


# Test 7: non-vacuous proof for test 6's narrowing gate


def test_partition_flags_a_moved_chip_via_db_field_non_vacuous() -> None:
    """Non-vacuous proof for test 6: flipping a synthetic chip's
    `protect_on_after` field from `True` to `False` between "before"/"after"
    in-memory DBs MUST make `_assert_two_partitions_match` raise, naming the
    moved chip and not an untouched control.

    `AT28C256` is the ALLOW chip that moves; the `AT28C16,AT28HC16,AT28HC16L`
    control does not. The synthetic dicts carry an explicit
    `protect_on_after` field, since `_partition_from_protect_on_after_field`
    reads only that field, never part-number tokens.
    """
    synthetic_db_before = {
        "SYNTHETIC_MFR": [
            {
                "part_number": "AT28C256",
                "programming": {"algorithm": 13, "protect_on_after": True},
            },
            {
                "part_number": "AT28C16,AT28HC16,AT28HC16L",
                "programming": {"algorithm": 13, "protect_on_after": False},
            },
        ]
    }
    allow_before, refuse_before = _partition_from_protect_on_after_field(
        synthetic_db_before
    )
    assert allow_before == ["SYNTHETIC_MFR/AT28C256"], (
        "Fixture setup error: expected exactly the AT28C256 synthetic chip "
        f"in ALLOW before the move, measured {allow_before!r}"
    )
    assert refuse_before == ["SYNTHETIC_MFR/AT28C16,AT28HC16,AT28HC16L"], (
        "Fixture setup error: expected the control chip in REFUSE before "
        f"the move, measured {refuse_before!r}"
    )

    synthetic_db_after = {
        "SYNTHETIC_MFR": [
            {
                "part_number": "AT28C256",
                "programming": {"algorithm": 13, "protect_on_after": False},
            },
            {
                "part_number": "AT28C16,AT28HC16,AT28HC16L",
                "programming": {"algorithm": 13, "protect_on_after": False},
            },
        ]
    }
    allow_after, _refuse_after = _partition_from_protect_on_after_field(
        synthetic_db_after
    )
    assert "SYNTHETIC_MFR/AT28C256" not in allow_after, (
        "Fixture setup error: the flipped chip must no longer measure ALLOW"
    )

    try:
        _assert_two_partitions_match(allow_before, allow_after, "before", "after")
    except AssertionError as exc:
        message = str(exc)
        assert "SYNTHETIC_MFR/AT28C256" in message, (
            "Non-vacuity failure: the raised message does not name the "
            f"moved chip. Message was: {message!r}"
        )
        assert "AT28C16" not in message, (
            "Non-vacuity failure: the raised message names the untouched "
            f"control chip, which never moved. Message was: {message!r}"
        )
    else:
        raise AssertionError(
            "Non-vacuity failure: flipping a synthetic chip's "
            "protect_on_after field did not make _assert_two_partitions_match "
            "raise -- the narrowing gate is vacuous."
        )
