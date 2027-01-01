# CLAUDE.md — Firestarter App

This repository holds the Python host CLI for the Firestarter EPROM programmer. The CLI talks to the
Arduino firmware over serial at 250000 baud.

## Tests

```bash
pip install -e '.[test]'                        # once: editable install with the test extra
ruff check firestarter/ tests/
ruff format --check firestarter/ tests/
FIRESTARTER_DEV_TOOLS=1 pytest tests/ -n auto   # the suite, as CI runs it
./firestarter_test.sh [EPROM]                   # integration test on a real board and chip
```

`ci.yml` runs the two `ruff` steps, the suite with `--cov=firestarter --cov-fail-under=70`, and
then `pip install -e .` and `firestarter --help`.

- **Set `FIRESTARTER_DEV_TOOLS=1`.** About fifty tests drive the `dev` commands. Without the
  variable a stable build registers only `dev read` and `dev test`.
- **CI runs Python 3.11.** The devcontainer runs a later Python. A later interpreter can change some
  snapshot failures into collection errors. A green local run therefore does not prove a green CI
  run. Run the suite on Python 3.11 before you trust the result.
- **Outside `/workspaces/firestarter_app` the snapshot tests test the wrong code.**
  `tests/test_characterization.py` (syrupy snapshots) and other CLI tests start the `firestarter`
  entry point on PATH. That is the editable install of the main checkout. Run from a worktree, they
  test the main checkout, so they can pass when CI fails. Put a shim named `firestarter` first on
  PATH:

  ```bash
  #!/bin/sh
  PYTHONPATH=<worktree> exec python3 -c 'import sys; from firestarter.main import main; sys.argv[0]="firestarter"; main()' "$@"
  ```

  `test_compare.py::TestImportPurity` and
  `test_diagnostic_report.py::test_report_module_is_orchestrator_only` start `python3 -I`, which
  imports the installed package. From a worktree they always fail. They pass in CI.
- The suite does not run the firmware. The chip protocols of the firmware are tested in
  `firestarter_protocol_tests` (see "The protocol tests copy some rows" below).

## CI and releases

**Only a version tag publishes this package.** A push to a branch never publishes. A push of a tag
`X.Y.Z`, `X.Y.ZbN` or `X.Y.ZrcN` that points at a commit on `main` starts `release.yml`:

1. It runs `ci.yml` as the gate.
2. It builds the sdist and the wheel once.
3. It creates the GitHub release (a pre-release for `b`/`rc`; Latest only for the highest stable
   version) and **uploads the same files to PyPI**. PyPI never accepts the same version two times.

**The version comes from the tag.** `setuptools-scm` writes `firestarter/_version.py` (gitignored) at
install and build time. Between tags the version is `<next>.devN+g<sha>`, a PEP 440 pre-release, so
a dev checkout behaves as a beta build. A checkout with no tags (a shallow clone) builds as
`0.1.devN`, so CI checks out with `fetch-depth: 0`. `publish.yml` is a manual re-publish of an
existing tag. To make a release, use the `release` skill of the meta repository.

**The binary-frame floor.** A commit that carries the binary command frame cannot be tagged below
`command_frame.MIN_FEATURE` (`3.3`). The meta release script and `release.yml` both refuse it,
because a JSON-era CLI of a lower feature version would install the firmware. `fw_release_gate`
refuses to install firmware below the same floor.

**`mypy` is not a CI gate.** Only the local `pre-commit` config runs it. That config runs
`ruff-check`, then `ruff-format`, then `mypy`.

**`ruff` checks only `firestarter/` and `tests/`.** No CI step lints, formats, type-checks or
measures coverage of `tools/`. The tests do run `tools/build_db.py` and its JSON inputs. The `ruff`
rule selection is `E`, `F`, `I` and `UP`, and the config ignores `E501`. A `# noqa` code outside that
selection has no effect.

**`mypy` is strict on some modules only.** An override in `pyproject.toml` lists the modules that
`mypy` checks strictly.

## Comments and messages

Comments, docstrings and messages say what the code does now, and the hardware, datasheet or
protocol facts that it depends on. Do not put decision logs in them: no planning, decision or
phase tags, no references to planning documents, no change history ("no longer", "previously",
"moved from"), no rejected alternatives, and no issue numbers. That history belongs in the commit
message and the pull request. A reserved ID gets a rule, not its history: "Do not reuse this ID."

## Architecture

### Key Files

- `firestarter/data/chip_database.json` — the generated chip database. **Do not edit it.**
- `firestarter/compare.py` — the one host-side comparison engine. `verify_eprom` and `chip_test`
  use it.
- `firestarter/py32_hid_isp.py` — the USB-HID ISP firmware-install backend for the
  `micropetal` board (MicroPetal Uno, PY32F071 ROM loader, `ffff:0448`). It needs hidapi, a
  default dependency. It keeps the config region at 0x0801E000 and the option bytes, and saves the
  whole flash to `~/.firestarter/backups/` before the mass erase. `fw --install` sends the ROM
  touch (open at 1200 baud, drop DTR) only to a port whose firmware identified itself as
  `micropetal`. The same touch starts the bootloader of a Leonardo.
- `firestarter/usb_boards.py` — the boards on the USB bus, from their USB identity only (no port
  is opened): Firestarter firmware, Arduino Uno, Leonardo, a USB-serial bridge, or a PY32 ROM
  loader. `fw` (`manage_firmware_update(auto_target=True)`, set only by the CLI) uses it to find
  the board, to ask which one when several are attached, and to pick the avrdude MCU probes.
  `tests/conftest.py` makes the bus empty for every test.
- `firestarter/avrdude_fetch.py` — finds avrdude (PATH, the Arduino IDE, PlatformIO, an earlier
  download). If there is none, the CLI asks, then downloads the avrdude 8.3 release build for the
  platform. Each build's SHA-256 is pinned in the module. The build is unpacked to
  `~/.firestarter/tools/`.
- `firestarter/py32_image.py` — the PY32F071 flash map and the Intel HEX / binary image loader
  that the HID install uses. The flash map mirrors the firmware linker script.

### Public API (`firestarter/api/`)

`firestarter.api.Session` is the library interface. The CLI is a wrapper around it, and so is the
desktop UI (`firestarter_ui`).
- Every `Session` method returns a value (`bytes`, `CompareOutcome`, `ChipIdResult`,
  `EraseResult`, `ProgrammerInfo`) or raises a typed exception. A method never returns False and
  logs the reason.
  - A check that fails before the port opens raises `RefusedError`. The CLI shows the text and
    exits 2.
  - An operation that starts and then fails raises `OperationFailedError`. `.cause` is the
    exception that ended it, and `.operation` is the step that failed.
- Progress goes to `on_progress(Progress)`. Cancel is a `threading.Event`. Neither prints
  anything.
- **Put a new pre-port check in `firestarter/api/checks.py`, not in a CLI handler.** A check in a
  handler is skipped by a library caller.
- `Session(port)` keeps its own port (`api/_config.py`) and writes `config.json` only with
  `persist_port=True`. The CLI builds its session with `Session.from_parts(...)` from its
  `AppContext`, so its tests can inject operator doubles.
- Through `Session`: `read`, `verify`, `blank`, `erase`, `id`, `write`, `ram-test`, `cal` and `fw`.
  The API also has `identify`, `firmware_status`, `releases`, `set_hardware_config` and
  `read_voltage`. `hw`, `config`, `vpp` and `vpe` call the hardware manager directly; they have no
  checks of their own. The `dev` commands are not in the API.
- `hardware_config()` reads what the board stores (`HardwareConfig`): the revision override
  (None when not set), the VPE divider R1/R2 and the voltage reference. `REVISION_OVERRIDES`,
  `R1_RANGE` and `R2_RANGE` give the values that `set_hardware_config` accepts, so a UI need
  not copy them.
- Firmware release helpers (`api/releases.py`, no port, no network): `is_newer_firmware`,
  `newer_release` (the update for a board), `default_release_channel` (what `releases()` lists
  by default) and `install_needs_empty_socket` (the Uno and the 328PB board share D0/D1 with the
  data bus, so the ZIF socket must be empty while their firmware is installed).
- `jumper_settings(revision, chip)` gives the shield jumper headers (`JumperSettings`) of a chip on
  the revision family of `ProgrammerInfo.revision` (`revision_family`). It opens no port. The data
  is `jumper_table.headers`, the same table that `info` draws.
- `rail_target(chip)` (`api/voltage.py`) gives the programming voltage of a chip (`RailTarget`):
  the rail the firmware uses (VPP through the drop resistor, or VPE), the target, and the
  acceptance window (below `low_mv` the firmware warns; above `high_mv` a write stops). It is
  None for a chip with no programming VPP. It opens no port. The route rule and the limits come
  from the generated `eprom_rows.VPP_PATHS` and the `VPP_*` values of `protocols`, the same
  tables the firmware is built from.
- `chip_operations(chip)` (`api/operations.py`) tells which of erase, blank check and chip ID a
  chip supports (`ChipOperations`), each an `OperationSupport` with the reason when it is not. It
  opens no port. Erase uses the rule of the `erase` command (`erase_support.erase_supported`).
  Blank check is for an electrically erasable chip or a UV-EPROM, not an SRAM or FRAM. Chip ID
  needs a chip ID in the database.
- Messages for the operator that are not the result go to `on_notice(Notice)`. The CLI prints
  them on stdout.
- `Session(verbose=True)` sets the firmware verbose flag on every chip operation. The CLI's `-v`
  does not: it only sets the log level. `capture_log(on_line)` sends every log record, debug
  included, to a callback as a `LogLine` (from any thread), until the returned `detach()`.
- **Nothing in the API may read stdin.** Each question goes to a callback. `FirmwareManager.confirm`
  and `.choose` take the place of the rich prompts. `update_firmware` answers no by default, and
  the CLI passes `confirm=None`, which asks on the console. `manage_firmware_update` records what
  it did in `last_update` (`FirmwareUpdate`). On a new failure path, call `_fail(message)` there,
  not `logger.error` and `return False`.
- `firestarter.api` is in the strict mypy list. It must not import click or tqdm, and it must not
  print. It loads rich only because `firmware.py` has the console prompts for `confirm=None`.

### Release-Channel Gate

`channel.py` decides what a build shows. `is_prerelease_build()` returns true for a PEP 440
pre-release: a `b`/`rc` tag, or any build between tags. Two lists control the gate:

- `BETA_ONLY_BOARDS` — boards that only a pre-release build shows. Two places enforce it.
  `cli_handlers.py` makes `_BOARD_CHOICES` at import, so `fw --help` on a stable build never shows a
  beta-only board. `firmware.py` refuses in `_install_with_hid_isp()` for library callers. To release a board to stable, delete it from `BETA_ONLY_BOARDS`.
- `BETA_ONLY_DEV_COMMANDS` — `dev` subcommands that a stable build does not register.

**Do not add an environment-variable gate. An environment variable fails open.** The one exception
is `FIRESTARTER_DEV_TOOLS`. It enables the gated `dev` subcommands only when its value is exactly
`1`, so it fails closed.

### Wire Protocol

The host sends each command as one binary command frame, framed as COBS with a CRC8, at 250000
baud (`serial_comm.py::send_command`). The code builds a command dict, and
`command_codec.encode_command` encodes the dict as the frame:

```
[0xF5 magic][version u8][cmd u8][flags u16 BE][length u16 BE][payload]
```

Each multi-byte field is big-endian. The payload has a fixed layout for each command: a 58-byte
memory payload, a 14-byte config payload, or no payload. The `algorithm` key goes into the
`protocol` field. The firmware dispatches on it.

**`firestarter/command_frame.py` is a generated file. Do not edit it.** The source of truth is
`tools/protocol/command_frame.toml` in the meta repository. Codegen runs only there
(`tools/protocol/sync_to_subrepos.sh`). The same run writes the golden vectors in
`tests/golden/command_vectors.json`. The firmware native tests decode the same frames.

The encoder raises `CommandEncodeError` for a key that the frame cannot carry, and for a value
that is out of range. It raises before the host opens a port. The firmware makes the same checks.
If a check fails, the firmware sends `MSG_ERR_BAD_COMMAND` (`0xC2`). Its parameter is a reason
code from `command_frame.REFUSALS`.

**Firmware older than the binary protocol** answers each binary frame with `MSG_ERR_BAD_FRAME`
(`0xA0`), because its JSON parser refuses the `0xF5` byte. `setup_command` then raises
`FirmwareOutdatedError`. One exception applies: the firmware-update read path (`fw`) sends the
version query again as the JSON `{"state":13}`. It does this so that it can read the version and the
board of the firmware that it is about to replace. No other path sends JSON.

**Firmware of another frame version** reads the magic and answers `MSG_ERR_FRAME_VERSION`
(`0xC3`), with the frame version it reads as the parameter. `setup_command` raises
`FirmwareFrameVersionError` (a `FirmwareOutdatedError` subclass). The message names the side to
upgrade. No path resends anything for it, `fw` included.

The firmware sends INIT, MAIN, END and status messages as catalog message ID frames. It still sends
`OK` and `DATA` as text lines. The host parser accepts the text prefixes `OK`, `DATA`, `ERROR`,
`WARN`, `INFO` and `DEBUG` (`serial_comm.py::EXPECTED_PREFIXES`).

The host reads the firmware buffer size from the `MSG_OK_READY` ack, and sizes its data chunks from
that value. If the ack has no size, the host uses 512.

### Database Pipeline

`firestarter/data/chip_database.json` is generated. **Never edit it.** To change a row, change
`tools/build_db.py`, `firestarter/data/pinouts.json` or a source file below, run
`python tools/build_db.py`, and commit the database together with the change.

`build_db.py` takes no arguments. Each run downloads the latest chip catalog, `infoic.xml`, from
the upstream default branch (`CHIP_CATALOG_URL`), and removes its XML comments before it parses
it: upstream has comments with `--`, which is malformed XML. This repository has no copy of the
XML. Because the catalog is always the latest one, a run can change rows that you did not touch.
Run it once on an unchanged tree first, then review the diff of your change on top of that
(`.claude/skills/devtest-rootcause/scripts/diff_db.py` in the meta repository diffs per chip).

For each upstream row the generator removes the names of `no_dip_names.json`, decodes the fields
(`tools/DECODE-NOTES.md` tells how), splits off the names of a `chip_overrides.json` row, and
applies `chip_overrides.json`, `command_cycles.json`, `margin_mode.json`,
`fast_algorithm.json` and `oe_chip_erase.json`. After the last upstream row it adds the rows of `extra_chips.json`.

The source files add to the generated data. Do not change a generated row in any other place. Each
has the shape of `chip_database.json`, `{"MANUFACTURER": [row, ...]}` with manufacturers and part
numbers sorted. A row holds the `part_number` of the generated row and only the fields that it
sets, with their values. No file holds a citation, a note or an old value.

- `tools/extra_chips.json` — full rows of real chips that `infoic.xml` does not list. It never
  changes a chip that `infoic.xml` has.
- `tools/chip_overrides.json` — the corrected value of a generated field. A `part_number` with
  some, but not all, names of an upstream row makes those names a row of their own. Give the
  names in upstream order.
- `tools/command_cycles.json` — `programming.unlock_addresses` of a protocol `0x06` row.
- `tools/margin_mode.json` — `programming.margin_mode` of a protocol `0x07` or `0x08` row,
  `true` or `false`. A `false` row adds no field. Each `0x07`/`0x08` row whose chip ID has the ST
  manufacturer code `0x20` must have a row here: the catalog does not tell the two ST programming
  flows apart (see `margin_mode` below).
- `tools/fast_algorithm.json` — `programming.fast_algorithm` of a protocol `0x07` or `0x08` row.
- `tools/oe_chip_erase.json` — `programming.oe_chip_erase` of a protocol `0x0D` row with
  `can_erase` and software data protection.
- `tools/no_dip_names.json` — names whose part has no DIP package, one per row.

**Fix the decode first.** A value that is wrong for a group of chips is a decode bug. Fix it in
`build_db.py` with a generic rule from catalog facts: the address width, the `<maps>` bond mask,
`electrical.type` or the protocol. Use a specific catalog value (`variant_lo`, a full `pin_map`)
only when nothing else separates the rows, and say in the pull request which rules are
hard-coded. Never use the variant high byte (`tools/DECODE-NOTES.md` §2). Add an override row only
for a fact that `infoic.xml` does not carry.

**The generator checks the source files.**

- It stops when a row of `chip_overrides.json`, `no_dip_names.json`, `command_cycles.json`,
  `margin_mode.json`, `fast_algorithm.json` or `oe_chip_erase.json` matches no generated row, or when one override row
  matches a whole upstream row and splits another one.
- It stops when a protocol `0x07`/`0x08` row with an ST chip ID (`0x20xx`) has no row in
  `margin_mode.json`. Read the programming flowchart of the datasheet. SET and RESET MARGIN MODE
  steps, with a MARGIN MODE AC table, give `true`. A margin circuit that is "automatically
  activated", or a flow without MARGIN MODE, gives `false`.
- It does not apply an override value that the decode already gives. It prints
  `REDUNDANT: MFG/PN: field value is the decoded value` on stderr instead. Remove that field from
  `chip_overrides.json`. When upstream corrects a value, its override becomes redundant like this.

After a change to `pinouts.json`, also make the firmware SDP test header again
(`tools/gen_sdp_bus_config.py`, see `DEVELOPMENT.md`).

**The protocol tests copy some rows.** `adapters/firestarter/rows.h` in
`firestarter_protocol_tests` holds, by hand, the row that this CLI sends for each baseline chip of
those tests (their `README.md`, "Chips"). `tools/check_protocol_rows.py` in the meta repository
compares the two; no CI runs it. When a
change moves the pin map, the bus lines, the protocol or the flags of a baseline chip, change its
row in `rows.h` too, and run `./ptest all --chip NAME` there.

Key fields per chip entry:

- `algorithm` — the upstream `protocol_id` integer. The firmware dispatches on it.
- `vpp_mv` — the VPP voltage in millivolts, decoded from the `voltages` field. Only a row whose
  protocol drives a programming voltage (`0x07`, `0x08`, `0x0B`, `0x10`) has it. It is 0 when the
  pin map has no `vpp-pin`, and the generator warns. A chip without it sends `vpp_mv` 0. See
  `tools/DECODE-NOTES.md` §14.
- `pinout` — the DIP pinout key. The key set is in `chip_database.json`.
- `vcc_mv` — the operating VCC. A 3 V part names it in the low nibble of the VPP byte. See
  `tools/DECODE-NOTES.md` §9.6. `resolve_chip` puts it in the command dict as `CHIP_VCC_KEY`, a
  host-only key that the encoder drops. The firmware sends its measured supply at the end of
  `MSG_OK_READY`, and `setup_command` (`_validate_supply_vcc`) compares the two before it answers
  the ack: a chip below 4.5 V needs a 3.3 V supply (at most 3.6 V), any other chip a 5 V supply
  (at least 4.0 V). An ack without the supply field counts as 5 V. A mismatch, a reading between
  the bands or a 0 reading raises `SupplyVoltageRefusedError` unless the operator gives `--force`.
- `non_volatile` — SRAM-class rows only (`electrical`). `true` when the part keeps its data
  without power: battery-backed NVRAM, timekeeper RAM or FRAM. The infoic protocol of the row
  decides it, not a flag. See `tools/DECODE-NOTES.md` §12.
- `nc_pins` — the address pins of `pinout` that the chip's infoic `<maps>` entry leaves unbonded.
  The generator omits the field when there are none, or when the map carries no connectivity
  (map 0). `info` labels these pins `NC`. The host gives the firmware only the address lines of the
  chip's own size (`memory-size`), so these pins are never on the address bus. See
  `tools/DECODE-NOTES.md` §11.
- `unlock_addresses` — protocol `0x06` rows only (`programming`). `[1365, 682]` (555h/2AAh) when
  the datasheet gives the command cycles at that pair. `convert_to_programmer` then sets
  `FLAG_UNLOCK_555` (`0x800`). A row without it uses 5555h/2AAAh. See `tools/DECODE-NOTES.md` §16.
- `can_erase` — `programming`, from infoic `flags` bit `0x10`: the catalog lists an erase for the
  chip. On protocol `0x0D` the host sets `FLAG_CAN_ERASE` only for a row with `can_erase`, and
  without `protect_off_before`/`protect_on_after` or with `oe_chip_erase`
  (`eeprom28c_erase_gate.py`). The firmware erase
  of `0x0D` puts VH (12 V) on /OE, and only the datasheets of those rows rate /OE for it. See
  `tools/DECODE-NOTES.md` §13.1. `rail_target` gives these rows the VPE target 12 V (11.5 V to
  12.5 V).
- `margin_mode` — protocol `0x07` and `0x08` rows only (`programming`). `true` when the
  datasheet programming flow sets MARGIN MODE before the first program pulse and resets it after
  the last. `convert_to_programmer` then sets `FLAG_MARGIN_MODE` (`0x1000`). MARGIN MODE puts VID
  on A9 and VPP on the VPP pin from the one rail of the shield, so `_map_data` sends `vpp_mv`
  `MARGIN_MODE_RAIL_MV` (12500), the one value in both ranges. The row keeps the datasheet VPP.
  `rail_target` gives the firmware edge: `low_mv` and `high_mv` are both 12500 (the firmware
  warns below 12.50 V and refuses above it, also with `--force`).
- `fast_algorithm` — protocol `0x07` and `0x08` rows only (`programming`). The name of the
  datasheet programming algorithm, a key of the generated `eprom_rows.ALGORITHMS`: `x25_3x`,
  `x15_4x` or `x20_1x` (the pulse count, then the overprogram factor). `convert_to_programmer`
  puts its code into the flag field `0x6000` (`ALGORITHM_FLAG_SHIFT` 13). The firmware then gives
  each byte that verifies after X pulses one overprogram pulse of factor × X pulse widths, and
  `write_budget` counts it. A row without it sends code 0: the row default of `eprom_rows.toml`.
  A firmware without the field refuses the frame (`MSG_ERR_BAD_COMMAND`, undefined flag bit).
- `oe_chip_erase` — protocol `0x0D` rows with `can_erase` and software data protection only
  (`programming`). `true` when the datasheet gives the Chip Erase with VH (12 V) on /OE and rates
  /OE for VH (AT28C256, AT28C010). The erase rule then accepts the row. A row with the SDP facts
  and without it gets no erase: some of those datasheets rate /OE only to 6.5 V.

`part_number` can hold more than one name in one comma-separated string, for example
`W27C512,W27E512`. An exact-string match on one part number therefore misses rows. Split the field
before you compare it.

A name can also select more than one row: the same part number under several manufacturers, or a
mode annotation such as `(RW)`/`(TEST)` that a stripped name matches. `find_chip_configs` returns
every row a name selects; a name as typed beats a stripped match. `PART@MANUFACTURER` selects one
manufacturer's rows: an exact manufacturer name, or a unique prefix of one (`27C128@MICROCHIP`).
`resolve_chip`, and so every hardware command, refuses (`AmbiguousChipNameError`) a name that also
selects rows that program differently, and lists a qualified name for each. `info` shows the first
row and names the others. `list`, `search` and completion mark or offer the qualified names
(`EpromDatabase.names_needing_qualifier`).

The pipeline skips a chip that has an unknown `protocol_id`, and shows a warning. `KNOWN_PROTOCOLS`
(from the generated `firestarter/protocols.py`) holds `0x05`, `0x06`, `0x07`, `0x08`, `0x0B`,
`0x0D`, `0x0E`, `0x10`, `0x27`, `0x28` and `0x29`.

**A row holds facts only.** The keys are `part_number`, `electrical`, `programming`, `pinout` and
`nc_pins` (`FACT_KEYS` in `build_db.py`). No row has a support status, a reason or a verification
note, and the generator never changes a fact to express a policy. `resolve_chip` refuses a chip
only when the shield cannot do the operation, and calculates each refusal from the facts: no
algorithm, VPP above 25 V, CE/OE or an address line on a pin the shield cannot drive, too few
address lines. `info` shows the same reason. The VCC is not a refusal of `resolve_chip`: only the
operation setup knows the programmer's supply (see `vcc_mv` above). See `tools/DECODE-NOTES.md`
§14.

### 5V-EEPROM promotion to `0x0D`

`classify()` in `tools/build_db.py` promotes 5V-EEPROM pinout clusters to `algorithm 0x0D`. The
firmware then sends them to `configure_eeprom28c`, which uses 5V VCC and no VPP regulator. Without
the promotion they go to `configure_eprom`. Two arms promote:

1. `pinout_key` is `DIP24_2816`. Promote for all protocols.
2. `proto_id` is `0x07`, `0x08` or `0x0B`, **and** one of these is true:
   - `pinout_key` is `DIP28_28C64` or `DIP28_28C256`.
   - `pinout_key` is `DIP28_2764`, `DIP28_27128` or `DIP28_27011`, and `flags & 0x10` is set.

A real 5V flash chip on the same DIP28 layout keeps its flash algorithm. A later arm handles it.
**Do not make either arm wider.**

**Why the promotion exists.** On the `DIP28_2764` pinout, socket pin 1 connects to the VPP
regulator output. `configure_eprom` sets `CTRL_VPP_P1_ENABLE` at 12V on each write pulse. On the
affected 28C-family 5V EEPROMs, physical pin 1 is the A14 address line, not VPP. 12V on pin 1
damages the part.

Rows on `DIP32_28C040` have the upstream `protocol_id` `0x0D`. `classify()` keeps that value, so
these rows need no promotion. WE is pin 31: infoic `<maps>` 9, 11 and 13 bond pin 31 and leave
pin 30 unbonded on the 28C512/28C010.

Seven chips stay on `0x07` and `configure_eprom`, and need 12V VPP: W27C512, SST27SF512,
SST27VF512, W27C257, W27E257, SST27SF256 and SST27VF256. They are electrically-erasable EEPROMs, not
UV-EPROMs. Their `electrical.type` is `EEPROM` and `flags & 0x10` is set. They use `DIP28_27512` or `DIP28_27256`. Both pinouts have a real VPP pin, so 12V on
that pin is correct.

### Constants

`firestarter/constants.py` duplicates values from the firmware. Change both sides together. The
command frame layout is not in this table: it is generated (see Wire Protocol).

| Block in `constants.py` | Firmware source of truth | Keep the same |
|---|---|---|
| Command codes, control flags, `CMD_FRAME_MAX` | `firestarter_fw/include/firestarter.h` | values |
| `CTRL_*` control-register bits | `firestarter_fw/include/rurp_pinout.h` | names and hex values |
| `REVISION_*` hardware revisions | `firestarter_fw/include/rurp_shield.h` | names and byte values |

The command-dict keys are not in `constants.py`. Use the generated `command_frame.KEY_*`.

The write-time values of the 27C EPROM rows (`max_pulses`, `energy_cap_us`, the fallback pulse
width) are in the generated `firestarter/eprom_rows.py`. **Do not edit it.** The meta repository
generates it, and the firmware's `include/eprom_rows.h`, from `tools/protocol/eprom_rows.toml`.
`write_budget.py` reads it.

The project reserves two revision bytes. `0xFF` shows that no EEPROM override is present. `0xFE`
(`REVISION_UNKNOWN`) shows that the ADC band-gap check found no band.

The project reserves control flag `0x08`. Never reuse it. Shipped hosts still send it.
