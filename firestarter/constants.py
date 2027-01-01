"""
Project Name: Firestarter
Copyright (c) 2025 Henrik Olsson

Permission is hereby granted under MIT license.
"""

FIRESTARTER_RELEASE_URL = (
    "https://api.github.com/repos/henols/firestarter_fw/releases/latest"
)

FIRESTARTER_RELEASES_URL = "https://api.github.com/repos/henols/firestarter_fw/releases"

FIRESTARTER_RELEASE_BY_TAG_URL = (
    "https://api.github.com/repos/henols/firestarter_fw/releases/tags/{tag}"
)

# Constants
BAUD_RATE = "250000"

# Command-channel frame size limit — Firmware sync: firestarter.h CMD_FRAME_MAX
# The transport's frame cap; a binary command frame is at most 65 B.
# Firmware parity: firestarter.h #define CMD_FRAME_MAX DATA_BUFFER_SIZE.
CMD_FRAME_MAX = 512


# Wire-protocol command codes — Firmware sync: firestarter.h
# cmd values carried in the header of each binary command frame.
# This ladder and firmware's CMD_* ladder in firestarter.h move together —
# every addition here must be mirrored there in the same change, and vice
# versa.
COMMAND_READ = 1
COMMAND_WRITE = 2
COMMAND_ERASE = 3

# Ordinal 4 is reserved. Do not reuse it for any new command, flag or
# meaning: a shipped host still sends it, and a new meaning would make that
# host silently drive a different operation.

COMMAND_CHECK_CHIP_ID = 5

# Ordinal 6 is reserved. Do not reuse it for any new command, flag or
# meaning: a shipped host still sends it, and a new meaning would make that
# host silently drive a different operation.

COMMAND_DEV_ADDRESS = 7
COMMAND_DEV_REGISTERS = 8

# Both SDP commands are unconditional in firmware (firestarter.h) — never
# DEV_TOOLS-gated, because they are real user-facing operations in every build.
# Their COMMAND_NAMES entries below are load-bearing, not cosmetic:
# COMMAND_NAMES[cmd] is dereferenced by _setup_operation and _operation_context
# (eprom_operations.py) — a missing entry is a KeyError at operation setup.
COMMAND_SDP_UNLOCK = 9
COMMAND_SDP_LOCK = 10

COMMAND_READ_VPP = 11
COMMAND_READ_VPE = 12
COMMAND_FW_VERSION = 13
COMMAND_CONFIG = 14
COMMAND_HW_VERSION = 15

# Protection-status read. A memory command on the
# firmware side (is_memory_cmd()'s ninth arm, firestarter.h) because the
# read is issued through firestarter_get_data, set only by
# configure_memory(). It maps to COMMAND_LOCK_STATUS by the default
# CMD_X -> COMMAND_X naming rule.
COMMAND_LOCK_STATUS = 16

# Firmware sync: firestarter.h CMD_DEV_ADC. Dev-gated on BOTH sides -- the
# firmware defines it only under -D DEV_TOOLS, which the beta channel injects
# and the stable build does not, so a stable image answers MSG_ERR_UNKNOWN_CMD.
# Ordinals 4 and 6 are reserved and never reused.
COMMAND_DEV_ADC = 17

# Firmware sync: firestarter.h CMD_RAM_TEST. A memory command in every build:
# the March C- test runs through the protocol handler's get/set data pointers.
# Firmware without it answers MSG_ERR_UNKNOWN_CMD before it touches the bus.
COMMAND_RAM_TEST = 18

COMMAND_NAMES = {
    COMMAND_READ: "READ",
    COMMAND_WRITE: "WRITE",
    COMMAND_ERASE: "ERASE",
    COMMAND_CHECK_CHIP_ID: "CHECK_CHIP_ID",
    COMMAND_DEV_ADDRESS: "DEV_ADDRESS",
    COMMAND_DEV_REGISTERS: "DEV_REGISTERS",
    COMMAND_SDP_UNLOCK: "SDP_UNLOCK",
    COMMAND_SDP_LOCK: "SDP_LOCK",
    COMMAND_READ_VPP: "READ_VPP",
    COMMAND_READ_VPE: "READ_VPE",
    COMMAND_FW_VERSION: "FW_VERSION",
    COMMAND_CONFIG: "CONFIG",
    COMMAND_HW_VERSION: "HW_VERSION",
    COMMAND_LOCK_STATUS: "LOCK_STATUS",
    COMMAND_DEV_ADC: "DEV_ADC",
    COMMAND_RAM_TEST: "RAM_TEST",
}

# Control Flags — Firmware sync: firestarter.h
# flags bitmask values carried in the header of each binary command frame.
FLAG_FORCE = 0x01
FLAG_CAN_ERASE = 0x02
FLAG_SKIP_ERASE = 0x04

# Control flag 0x08 is reserved. Do not reuse it for any new control flag: a
# shipped host still sends 0x08 on every `write -b` and on `dev test`'s
# masked UV slot writes, and a new meaning would make that host silently
# turn it on. `write -b` is accepted and has no effect: the write does no
# blank check before it starts.

FLAG_VPE_AS_VPP = 0x10

FLAG_OUTPUT_ENABLE = 0x20
FLAG_CHIP_ENABLE = 0x40

FLAG_VERBOSE = 0x80

# Firmware's ctrl_flags is uint32_t, so 0x100 is in range.
# NOTE: CTRL_VPP_VPE_DROP_ENABLE further below also has the value 0x100, but
# it lives in the separate control-register namespace (mirror of
# rurp_pinout.h), is documentary only (Python never writes the control
# register), and has its own separate parity leg. The two 0x100s are
# unrelated wire vs. control-register values and must not be conflated.
# SDP auto-unlock tripwire. This bit is OFF by default on every write, so
# the host's SDP auto-unlock is on by default; the CLI has no standalone
# `dev sdp` subcommand. Do not change this bit's semantics or the edit points
# that set it. See
# test_dev_sdp_removal_is_safe_only_because_auto_unlock_is_default_on.
FLAG_SKIP_SDP_UNLOCK = 0x100

# Firmware sync: firestarter.h FLAG_SKIP_FINAL_VERIFY. Drops the board's final
# full-block verify pass on 0x07/0x08 when `write --verify` reads the region
# back on the host. Firmware without it ignores the bit and verifies anyway.
FLAG_SKIP_FINAL_VERIFY = 0x200

# Firmware sync: firestarter.h FLAG_OP_VOLTAGE. Says that `vpp_mv` in this
# frame is the validated voltage for THIS operation (erase or chip-ID read),
# not the programming voltage. A DAC-regulated board (MicroPetal Uno with the
# VPP DAC option) refuses a standalone erase or chip-ID command
# without it. A manual board ignores it. The host sets it only for a chip
# whose database row names that operation's voltage.
FLAG_OP_VOLTAGE = 0x400

# Firmware sync: firestarter.h FLAG_UNLOCK_555. Protocol 0x06 sends its unlock
# and command cycles at 555h/2AAh, not at 5555h/2AAAh. The host sets it for a
# chip whose database row has `unlock_addresses` [0x555, 0x2AA]. A part that
# compares A14-A0 or A11-A0 in a command cycle ignores the other pair.
FLAG_UNLOCK_555 = 0x800
# Firmware sync: firestarter.h FLAG_BOOT_BLOCK_LOCKOUT, the same bit on
# protocol 0x05. The 0x05 erase and write read the boot block lockout in
# software product-ID mode (00002h, and 14 below the top) only with it: only a
# part with boot blocks defines those addresses. Set for a chip whose database
# row has `boot_block_lockout`.
FLAG_BOOT_BLOCK_LOCKOUT = 0x800
UNLOCK_555_ADDRESSES = [0x555, 0x2AA]

# Firmware sync: firestarter.h FLAG_MARGIN_MODE. The 0x07/0x08 write sets
# MARGIN MODE before the first program pulse of each block and resets it after
# the last. The host sets it for a chip whose database row has
# `margin_mode`. MARGIN MODE puts VID on A9 and VPP on the VPP pin from the one
# rail of the shield. 12.50 V is the one value in both ranges of these parts
# (VPP 12.75 V +/- 0.25 V, VID 11.5 V to 12.5 V), so the host asks for it.
# Firmware sync: eprom.h EPROM_MARGIN_RAIL_MV. Before a MARGIN MODE write the
# firmware refuses a rail above this value (also with --force) and warns below
# it.
FLAG_MARGIN_MODE = 0x1000
MARGIN_MODE_RAIL_MV = 12500

# Non-wire hint carried by `convert_to_programmer` output: the database's
# per-operation voltages, {"erase": mV, "chip-id": mV}. `_setup_operation`
# applies it; the command encoder drops it.
OPERATION_VOLTAGES_KEY = "operation-voltages"

# Non-wire key that `resolve_chip` adds to the programmer dict: the chip's
# operating VCC in mV. `SerialCommunicator.setup_command` compares it with the
# supply that the programmer reports in its setup ack; the command encoder
# drops it.
CHIP_VCC_KEY = "vcc_mv"

# Non-wire key: when true, a supply mismatch is a warning, not a refusal, as
# with FLAG_FORCE. For a command whose --force must not set a wire flag. The
# command encoder drops it.
SUPPLY_OVERRIDE_KEY = "supply-override"

# The host-only keys of a command dict. The command encoder drops them.
HOST_ONLY_KEYS = frozenset((OPERATION_VOLTAGES_KEY, CHIP_VCC_KEY, SUPPLY_OVERRIDE_KEY))

# Command-dict keys are generated: command_frame.KEY_* (from the meta repo's
# tools/protocol/command_frame.toml). Absent-semantics of two of them:
# - KEY_PAGE_SIZE: emitted by database.convert_to_programmer only when the DB
#   supplies a page size. When absent, firmware falls back to its own named
#   AT28C page-size floor constant.
# - KEY_REGION_END: emitted by _setup_operation in eprom_operations.py, because
#   the region is a property of the operation, not of the chip row. Absent
#   means the WHOLE DEVICE, the opposite of page-size: this field guards a
#   relaxation of an existing whole-device check, so falling back to the
#   stricter behaviour on absence is the safe direction.

# RURP Control Register Bits — mirror of firestarter/include/rurp_pinout.h
# Documentary only — Python does not write the control register directly
# (firmware owns that). Used by `firestarter dev registers --firestarter`
# and similar host-side helpers. Keep in sync with rurp_pinout.h.
CTRL_VPP_VPE_DROP_ENABLE = 0x100
CTRL_VPP_REGULATOR_ENABLE = 0x080
CTRL_READ_WRITE = 0x040
CTRL_ADDRESS_LINE_18 = 0x020
CTRL_ADDRESS_LINE_17 = 0x010
CTRL_VPP_P1_ENABLE = 0x008
CTRL_VPE_ENABLE = 0x004
CTRL_VPP_A9_ENABLE = 0x002
CTRL_ADDRESS_LINE_16 = 0x001

# RURP Hardware Revisions — mirror of firestarter/include/rurp_shield.h
# REVISION_* enum. Documentary only — Python does not perform the ADC
# band-detect (firmware owns that). Used by host-side mapping of the
# MSG_OK_REV physical-u8 byte to a silkscreen-version string for log /
# CLI output. Keep in sync with rurp_shield.h.
# 0xFF is reserved as the EEPROM-override-absent sentinel (see
# rurp_config_utils.cpp).
REVISION_0 = 0x00
REVISION_1 = 0x01
REVISION_2_0 = 0x02  # broad bucket: covers Rev 2.0 / 2.1 / 2.2 (R41=4k7)
REVISION_2_1 = 0x03  # via EEPROM override only — ADC cannot distinguish
REVISION_2_2 = 0x04  # via EEPROM override only — ADC cannot distinguish
REVISION_2_3 = 0x05  # R41=10k physical detect
REVISION_UNKNOWN = 0xFE  # ADC band-gap or pre-detect-resistor + A2 indeterminate

# Accepted bands for the stored voltage-divider resistors and the calibrated
# bandgap. Firmware sync: rurp_shield.h VALUE_R1_MIN/MAX and
# VALUE_R2_MIN/MAX (+/-25 % of 270000 and 44000 ohm), and rurp_voltage_math.h
# RURP_BANDGAP_MIN_MV/MAX_MV. The firmware refuses a config command with a
# value outside these bands; the host refuses it first.
CONFIG_R1_MIN = 202500
CONFIG_R1_MAX = 337500
CONFIG_R2_MIN = 33000
CONFIG_R2_MAX = 55000
CONFIG_BANDGAP_MIN_MV = 1000
CONFIG_BANDGAP_MAX_MV = 1200
# The AVR ADC is 10-bit. The bandgap count in MSG_OK_CFG is against this full
# scale (rurp_voltage_math.h RURP_ADC_FULL_SCALE).
BANDGAP_ADC_FULL_SCALE = 1024
# A board with no bandgap calibration (bandgap count 0 in MSG_OK_CFG, the PY32
# boards) reads its rails against VREFINT at this fixed value. It ignores the
# stored bandgap_mv.
FIXED_VREFINT_MV = 1200
