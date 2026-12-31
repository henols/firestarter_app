"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Tests for the binary command frame encoder (firestarter/command_codec.py).

The golden frames in tests/golden/command_vectors.json are generated in the
meta repo from tools/protocol/command_frame.toml by a reference encoder. The
firmware's native suite decodes the same frames, so a host encoding that
matches them is a host encoding the firmware reads.
"""

import json
from pathlib import Path

import pytest

from firestarter import command_frame as cf
from firestarter import eprom_rows
from firestarter.command_codec import (
    CommandEncodeError,
    command_ordinal,
    encode_command,
    encode_legacy_fw_version_query,
)
from firestarter.constants import (
    COMMAND_CONFIG,
    COMMAND_FW_VERSION,
    COMMAND_NAMES,
    COMMAND_READ,
    COMMAND_WRITE,
    FLAG_MARGIN_MODE,
    FLAG_OP_VOLTAGE,
    FLAG_SKIP_FINAL_VERIFY,
    FLAG_SKIP_SDP_UNLOCK,
    FLAG_UNLOCK_555,
)
from firestarter.database import ROM_CE, ROM_OE, EpromDatabase

_VECTORS = json.loads(
    (Path(__file__).resolve().parent / "golden" / "command_vectors.json").read_text()
)
_ACCEPT = _VECTORS["accept"]

_READ_27C512 = {
    "cmd": COMMAND_READ,
    "memory-size": 65536,
    "algorithm": 7,
    "pin-count": 28,
    "vpp_mv": 12500,
    "bus-config": {"bus": list(range(16))},
}


def _with(**changes):
    command = json.loads(json.dumps(_READ_27C512))
    for key, value in changes.items():
        command[key.replace("_", "-") if key != "vpp_mv" else key] = value
    return command


def _with_bus(**changes):
    command = json.loads(json.dumps(_READ_27C512))
    command["bus-config"].update({k.replace("_", "-"): v for k, v in changes.items()})
    return command


def test_golden_vector_set_is_not_empty():
    # The parametrized vector tests below would pass on an empty set.
    assert _ACCEPT
    assert _VECTORS["refuse"]


@pytest.mark.parametrize("vector", _ACCEPT, ids=[v["name"] for v in _ACCEPT])
def test_encoder_reproduces_every_golden_frame(vector):
    command = {"cmd": vector["cmd"], "flags": vector["flags"], **vector["fields"]}
    assert encode_command(command).hex() == vector["frame"]


def test_state_key_is_the_same_as_cmd():
    assert encode_command({"state": COMMAND_FW_VERSION}) == encode_command(
        {"cmd": COMMAND_FW_VERSION}
    )


def test_absent_flags_encode_as_zero():
    assert encode_command({"state": COMMAND_FW_VERSION}) == bytes.fromhex(
        "f5010d00000000"
    )


def test_every_host_command_has_a_payload_kind():
    for cmd in COMMAND_NAMES:
        assert cmd in cf.PAYLOAD_KIND, f"command {cmd} has no payload kind"
    assert 4 not in cf.PAYLOAD_KIND and 6 not in cf.PAYLOAD_KIND


@pytest.mark.parametrize(
    "command",
    [
        _with(pin_count=True),
        {"state": COMMAND_FW_VERSION, "flags": True},
        _with_bus(bus=[True, 1, 2]),
        _with_bus(rw_pin=False),
    ],
    ids=["pin-count", "flags", "bus line", "rw-pin"],
)
def test_bool_is_not_an_integer(command):
    with pytest.raises(CommandEncodeError):
        encode_command(command)


def test_every_frame_field_has_one_key_constant():
    field_keys = {name: key for name, key, _, _, _ in cf.MEMORY_FIELDS}
    field_keys.update({name: key for name, key, _, _ in cf.CONFIG_FIELDS if key})
    constants = {
        name[len("KEY_") :].lower(): value
        for name, value in vars(cf).items()
        if name.startswith("KEY_")
    }
    assert constants == field_keys


def test_every_database_chip_encodes_for_every_memory_command():
    """Every chip the database ships must survive the encoder's checks, and
    carry the three fields the firmware requires of a memory command.
    vpp_mv may be 0: a chip with no programming voltage sends none.

    The exceptions are the rows whose pin map puts an address line on a
    socket pin that the shield drives as CE (0x100) or OE (0x101): the TI 2532
    (A11 on pin 18, CE) and the 27C301/27C1000 rows (A16 on pin 24, OE). The
    frame refuses them, and resolve_chip refuses the same rows before a port opens.
    """
    db = EpromDatabase(skip_local_override=True)
    encoded, refused = 0, []
    for mfg, chips in db.proms.items():
        for chip in chips:
            # Map the row itself: a by-name lookup returns an earlier row for
            # every part number that another row shares.
            wire = db.convert_to_programmer(db.map_chip_record(chip, mfg))
            for key in ("memory-size", "algorithm", "pin-count"):
                assert wire.get(key), f"{chip.get('part_number')}: '{key}' is zero"
            try:
                for cmd in (COMMAND_READ, COMMAND_WRITE):
                    frame = encode_command({**wire, "cmd": cmd})
                    assert len(frame) == cf.HEADER_SIZE + cf.MEMORY_SIZE
            except CommandEncodeError as e:
                bus = wire["bus-config"]["bus"]
                line = ROM_CE if ROM_CE in bus else ROM_OE
                assert f"'bus' line {line}" in str(e)
                refused.append(f"{mfg}/{chip.get('pinout')}")
                continue
            encoded += 1
    assert sorted(set(refused)) == [
        "FUJITSU/DIP32_27C301",
        "HITACHI/DIP32_27C301",
        "SGS-THOMSON/DIP32_27C301",
        "TEXAS INSTRUMENTS/DIP24_2532",
    ]
    assert len(refused) == 6
    assert encoded == sum(len(chips) for chips in db.proms.values()) - len(refused)


def test_config_payload_marks_only_present_values():
    frame = encode_command({"state": COMMAND_CONFIG, "r1": 270000})
    payload = frame[cf.HEADER_SIZE :]
    assert payload[0] == 0x01
    assert payload[1:5] == (270000).to_bytes(4, "big")
    assert payload[5:] == bytes(cf.CONFIG_SIZE - 5)


# Refusals: each check is shown to refuse, and its boundary to pass.


@pytest.mark.parametrize(
    "command",
    [
        _with(value=42),
        _with_bus(cs_pin=3),
        {"state": COMMAND_FW_VERSION, "address": 0},
        {"state": COMMAND_CONFIG, "r3": 1},
    ],
    ids=[
        "unknown-memory-key",
        "unknown-bus-key",
        "payload-on-simple",
        "unknown-config-key",
    ],
)
def test_unknown_keys_are_refused(command):
    with pytest.raises(CommandEncodeError, match="cannot carry"):
        encode_command(command)


def test_missing_command_ordinal_is_refused():
    with pytest.raises(CommandEncodeError, match="neither 'cmd' nor 'state'"):
        command_ordinal({"flags": 0})


@pytest.mark.parametrize(
    "command",
    [
        _with(memory_size=1 << 32),
        _with(memory_size=-1),
        _with(algorithm=256),
        _with(vpp_mv=0x10000),
        _with(memory_size="65536"),
        _with(address=None),
        {"state": COMMAND_CONFIG, "bg": 0x10000},
    ],
    ids=[
        "u32-overflow",
        "negative",
        "u8-overflow",
        "u16-overflow",
        "string",
        "none",
        "config-u16",
    ],
)
def test_values_outside_their_field_are_refused(command):
    with pytest.raises(CommandEncodeError, match="must be an integer"):
        encode_command(command)


def test_field_maxima_pass():
    encode_command(_with(memory_size=0xFFFFFFFF, algorithm=0xFF, vpp_mv=cf.VPP_MAX_MV))


def test_bus_line_at_bus_width_is_refused_and_last_line_passes():
    encode_command(_with_bus(bus=[cf.BUS_LINES - 1]))
    for bus_key in ("bus", "static_high"):
        with pytest.raises(CommandEncodeError, match="outside bus lines"):
            encode_command(_with_bus(**{bus_key: [cf.BUS_LINES]}))
    for pin_key in ("rw_pin", "vpp_pin"):
        encode_command(_with_bus(**{pin_key: cf.BUS_LINES - 1}))
        with pytest.raises(CommandEncodeError, match="outside bus lines"):
            encode_command(_with_bus(**{pin_key: cf.BUS_LINES}))


def test_duplicate_address_line_is_refused():
    with pytest.raises(CommandEncodeError, match="twice"):
        encode_command(_with_bus(bus=[0, 1, 1]))


def test_more_address_lines_than_the_frame_carries_is_refused():
    encode_command(_with_bus(bus=list(range(cf.ADDRESS_LINES))))
    with pytest.raises(CommandEncodeError, match="address lines"):
        encode_command(_with_bus(bus=list(range(cf.ADDRESS_LINES + 1))))


@pytest.mark.parametrize("key", ["read-settling-delay", "read-strobe-us"])
def test_read_timing_above_the_cap_is_refused(key):
    encode_command({**_READ_27C512, key: cf.READ_TIMING_MAX_US})
    with pytest.raises(CommandEncodeError, match="at most"):
        encode_command({**_READ_27C512, key: cf.READ_TIMING_MAX_US + 1})


def test_vpp_above_the_database_maximum_is_refused():
    encode_command({**_READ_27C512, "vpp_mv": cf.VPP_MAX_MV})
    with pytest.raises(CommandEncodeError, match="at most"):
        encode_command({**_READ_27C512, "vpp_mv": cf.VPP_MAX_MV + 1})


def test_the_retired_vcc_key_is_refused():
    """The host back-solves the bandgap and sends it as `bg`. The frame keeps
    the `vcc` offset, but no command dict can set it."""
    with pytest.raises(CommandEncodeError, match="vcc"):
        encode_command({"state": COMMAND_CONFIG, "vcc": 5012})


def test_a_retired_config_field_keeps_its_offset_and_is_never_present():
    frame = encode_command({"state": COMMAND_CONFIG, "bg": 1100})
    payload = frame[cf.HEADER_SIZE :]
    assert len(payload) == cf.CONFIG_SIZE
    assert payload[0] == 0x10  # only the bg bit
    assert payload[-2:] == (1100).to_bytes(2, "big")


@pytest.mark.parametrize("rev", [0, cf.REVISION_MAX, 0xFF])
def test_a_known_revision_or_a_clear_is_accepted(rev):
    encode_command({"state": COMMAND_CONFIG, "rev": rev})


@pytest.mark.parametrize("rev", [cf.REVISION_MAX + 1, 0xFE])
def test_an_unknown_revision_is_refused(rev):
    with pytest.raises(CommandEncodeError, match="255 to clear"):
        encode_command({"state": COMMAND_CONFIG, "rev": rev})


def test_undefined_flag_bits_are_refused():
    encode_command({**_READ_27C512, "flags": cf.FLAGS_MASK})
    encode_command({**_READ_27C512, "flags": FLAG_SKIP_SDP_UNLOCK})
    encode_command({**_READ_27C512, "flags": FLAG_SKIP_FINAL_VERIFY})
    encode_command({**_READ_27C512, "flags": FLAG_OP_VOLTAGE})
    encode_command({**_READ_27C512, "flags": FLAG_UNLOCK_555})
    encode_command({**_READ_27C512, "flags": FLAG_MARGIN_MODE})
    encode_command({**_READ_27C512, "flags": eprom_rows.ALGORITHM_FLAG_MASK})
    for bit in (0x08, 0x8000):
        with pytest.raises(CommandEncodeError, match="outside"):
            encode_command({**_READ_27C512, "flags": bit})


# The one JSON frame this host may still send.


def test_legacy_version_query_is_the_json_era_bytes():
    assert (
        encode_legacy_fw_version_query({"state": COMMAND_FW_VERSION}) == b'{"state":13}'
    )
    assert (
        encode_legacy_fw_version_query({"state": COMMAND_FW_VERSION, "flags": 0x80})
        == b'{"state":13,"flags":128}'
    )


def test_binary_magic_cannot_start_a_json_text():
    """JSON-era firmware rejects the frame on byte 0 alone: jsmn refuses any
    byte outside 32..126 when it scans a primitive."""
    assert not 32 <= cf.MAGIC <= 126


def test_operation_voltage_hint_is_not_a_wire_key():
    """The host-only per-operation voltage hint is dropped, not refused."""
    from firestarter.constants import OPERATION_VOLTAGES_KEY

    plain = encode_command(_READ_27C512)
    hinted = encode_command({**_READ_27C512, OPERATION_VOLTAGES_KEY: {"erase": 1}})
    assert plain == hinted
