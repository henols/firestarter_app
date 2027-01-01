<p align="left"><img src="https://raw.githubusercontent.com/henols/firestarter/main/images/branding/firestarter_logo_horizontal.png" alt="Firestarter EPROM Programmer" width="400"></p>

# DECODE-NOTES.md: how `build_db.py` decodes `infoic.xml`

This document records how `tools/build_db.py` decodes the fields of the upstream `infoic.xml` chip
catalog. For each field, it gives the decode rule and the upstream source that supports the rule.
It covers the `variant` field (low byte and high byte), `pulse_delay`, the `voltages` word, and
the VPP rails that the RURP shield can supply.

A `[VERIFIED: upstream database.c#Lxxx @ <SHA>]` marker cites one upstream source line at one
upstream commit. `build_db.py` and `diff_db.py` use the same marker.

---

## 0. The reference upstream commit

`build_db.py` downloads the chip catalog. `CHIP_CATALOG_URL` follows upstream `master`. The decode
logic was last verified against this revision:

```
a8efaedc236c1d9718bd28299dfbb99536b010ff
```

The catalog and the source files that the markers cite (`database.c`, `database.h` and the
constants header `minipro.h`) are in the minipro repository,
`https://gitlab.com/DavidGriffith/minipro`, at that commit. The short form is **`a8efaedc`**. All `[VERIFIED: ... @ a8efaedc]` markers in `build_db.py`,
`diff_db.py` and this document refer to this commit.

This repository has no copy of `infoic.xml`. Regeneration is no longer reproducible, because
upstream `master` can change. Review the database diff before you commit it.

A path in `datasheets/` in this document is a citation. The files are not in this repository. Commit `e58f020` is the last one that has them.

---

## 1. LOW byte: `variant & 0xFF` (pinout-family sub-discriminator)

`resolve_pinout_key` in `build_db.py` uses the variant **low** byte (`variant_lo`) to select the
pinout family inside one physical layout cluster (`pm_idx`).

`pm_idx` is the low byte of `pin_map`. For the 32-pin cluster, `pin_map` is `0x600C`, so `pm_idx`
is `0x0C` (12). `resolve_pinout_key` switches on `pm_idx`, not on the full `pin_map`.

These are the `variant_lo` values that `resolve_pinout_key` switches on:

| `pm_idx` | `variant_lo` | resolved pinout | note |
|----------|--------------|------------------|------|
| 23 (24-pin) | `0x01` | `DIP24_2732` | 4KB UV-EPROM |
| 23 (24-pin) | `0x10` | `DIP24_2816` | 28C-family 5V EEPROM. This is the reliable 28C discriminator, because many 28C parts have `flags=0x0000`. |
| 23 (24-pin) | else (`0x00`) | `DIP24_2716` | 2KB UV-EPROM |
| 22 (28-pin) | `0x10` | `DIP28_27512` | **VPP on pin 22** (OE/VPP shared) |
| 22 (28-pin) | `0x11` | `DIP28_27256` | **VPP on pin 1** |
| 22 (28-pin) | else, `pin_map` `0x90000c16` | `DIP28_27011` | 27011 page-addressed EPROM. Only the 27011 rows carry this `pin_map` in the cluster. Paging is not implemented (henols/firestarter#136). The map has fewer address lines than the size needs, so `resolve_chip` refuses these rows (§14). |
| 22 (28-pin) | else | `DIP28_27128` | 27128 / 27C128 layout. `<maps>` index 22 bonds pin 26 as A13. |
| 21 (28-pin) | any | `DIP28_2764` | 2764 / 27C64 layout. `<maps>` index 21 leaves pin 26 unbonded. |
| 12 (32-pin) | `0x03` | `DIP32_27C801` | 1 MB 27C080 / M27C801 class. **A19 on pin 1**, VPP on pin 24 shared with /OE. |
| 12 (32-pin) | `0x02` | `DIP32_STD` | 512 KB 27C040 class. Pin 1 = VPP, pin 31 = A18. |
| 12 (32-pin) | `0x00` | `DIP32_27C301` | Mask-ROM-compatible 27C301 / 27C1000 class: MBM27C1000, MBM27C2000, HN27C301G, HN27C301AG, M27C1000. **OE on pin 2, A16 on pin 24**, the JEDEC pins swapped. The shield drives pin 24 as OE, so `resolve_chip` refuses these rows: the chip is not supported (henols/firestarter#70, §14). |
| 12 (32-pin) | else | `DIP32_27C020` through the residual `_PGM_ON_PIN31_MAX_SIZE` size arm | The `0x01` class, and the `0x00` and `0x04` classes of the other maps. The size threshold still separates them (see below). |
| 10 (32-pin, protocol `0x10`) | `0x10`, `0x11` | `DIP32_28F001BX` | P28F001BX-T/-B and CAT28F001P-T/-B (`0x10` top, `0x11` bottom boot block). **RP# on pin 30** is held high; low is deep power-down (`28F001BX.pdf` p.7, p.8; `CAT28F001P.pdf` p.7, p.10). Map 10 leaves pin 30 unbonded, so the mask cannot find RP# (henols/firestarter#267). |
| 0 (28-pin SRAM, 13 address lines) | `0x26` | `DIP28_NVRAM_8K` | DS1225(RW), BQ4010YMA(RW), FM1608, FM16W08, M48T59/M48Z59. Pin 26 is **not** held high: NC on these parts, and the open-drain IRQ/FT output on the M48T59 (`M48T59.pdf` p.2, p.12; henols/firestarter#286). Chosen in `sram28_key()`. |
| 0 (28-pin SRAM, 13 address lines) | else (`0x00`, `0x2E`) | `DIP28_6264` | 6264 class (CS2 on pin 26) and the M48T08 group (`0x2E`, E2 on pin 26): pin 26 is held high. |

The two `variant_lo` values of the last three rows are correlations at `a8efaedc`, not an upstream
meaning: each selects exactly the rows named, and the datasheets of those rows confirm the pin.
No pinout rule uses the high byte (§2).

Three other pinout rules need no `variant_lo`:

- **28-pin, `pm_idx` 0, protocol `0x05` → `DIP28_AT29C256`.** The only rows are AT29C256 and
  AT29LV256. **WE on pin 1, A14 on pin 27**, the reverse of the AT28C256 (`AT29C256.pdf` p.1;
  henols/firestarter#277).
- **32-pin, `pm_idx` 0, SRAM → `DIP32_SRAM` / `DIP32_SRAM_CS2` / `DIP32_NVRAM_128K`**
  (`sram32_key()`). A JEDEC 32-pin SRAM has **WE on pin 29, A14 on pin 3, A15 on pin 31**; a
  32-pin flash has A14 on pin 29, A15 on pin 3 and WE on pin 31 (`HM628128D.pdf` p.3,
  `DS1245Y-AB.pdf` p.1, `M48T128Y.pdf` Figure 1; henols/firestarter#314). With 17 address lines
  or fewer, pin 30 is CS2 (628128, W24010) or NC, and `DIP32_SRAM_CS2` holds it high
  (henols/firestarter#287). The protocol `0x0E` rows of 17 address lines (DS1245(RW),
  BQ4013YMA(RW), M48T128/M48T129/M48Z128/M48Z129) get `DIP32_NVRAM_128K`, which does **not**
  hold pin 30 high: it is the open-drain IRQ/FT output on the M48T129Y and the open-drain BL
  output on the M48Z129Y (`M48T129Y.pdf` p.5, p.6; `M48Z129Y.pdf` p.4; henols/firestarter#429),
  and NC on the others.
- **32-pin protocol `0x05`/`0x06` with pin 1 bonded → `DIP32_29F002`** (§11).

**The 32-pin `proto_id == 0x08` cluster.** An earlier rule ignored `variant_lo` in this cluster and
used a `mem_size` threshold. That rule put every chip above 256 KB on `DIP32_STD` with
`vpp-pin: [1]`. Eight 1 MB rows got the wrong pinout: `AM27C080`, `AM27LV080`, `AT27C080`,
`M27C801` (two rows), `MX27C8000`, `MX27C8000A` and `UPD27C8001`. On that class, pin 1 is A19, not
VPP.

The current rule forks on `variant_lo` inside the `proto_id == 0x08` branch, the same as the 24-pin
and 28-pin arms. The `mem_size` threshold stays only as the residual fall-through arm.
`SST37VF040` (`pm_idx` 13, `variant_lo` 0x04, 524288 bytes) must stay on `DIP32_STD`, and a pure
`variant_lo` ladder would move it. A run of the current rule over all 767 filtered `infoic.xml` rows
changed exactly 8 rows: the eight parts named above.

**Critical:** never swap `0x10 → DIP28_27512` (VPP pin 22) and `0x11 → DIP28_27256` (VPP pin 1).
A swap puts 12 V on the wrong pin and can damage the chip.

**Critical:** keep the 32-pin `variant_lo` fork **inside** the `proto_id == 0x08` test. Protocol
`0x10` rows at `pm_idx` 10 and 13 have `variant_lo` values `0x10` through `0x13`. If the fork moves
above the protocol test, Intel flash parts get the wrong layout. The `0x10` rows have their own arm
before the `0x07`/`0x08` arm: map 13 gives `DIP32_SST39SF040`, and every other map gives
`DIP32_28F020` (§11).

---

## 2. HIGH byte: `variant >> 8` (T56/T76 `algo_number`), NOT a classifier

### 2.1 The source-grounded truth

The variant **high** byte is the upstream implementation’s **`algo_number`**. It selects one FPGA algorithm file for
the **T56/T76** programmers, inside one protocol. The upstream implementation uses it at exactly one place:

```c
// upstream src/database.c#L1918 — function get_algorithm()
uint8_t algo_number = (uint8_t)(device->variant >> 8);
...
// database.c#L1953-L1981
snprintf(algo_str, sizeof(algo_str), "%02X", algo_number);
char *name = stpcpy(algorithm->name, entry);   // entry = algo_table[protocol_id-1]
strcat(name, algo_str);                          // e.g. "ROM28P" + "41" => "ROM28P41"
```

`[VERIFIED: upstream database.c#L1918-L1985 @ a8efaedc]`

- `algo_table` (`database.c#L334`) uses **`protocol_id`** as its index, NOT the variant high byte.
  The high byte is a **hex suffix** on the algorithm name of the protocol. The suffix selects one
  algorithm or bitstream file for the T56/T76 programmer firmware.
- On the TL866II and RURP path, the upstream implementation does **not** read the high byte for classification,
  electrical type, pinout or VPP. `variant` occurs at exactly two sites in `database.c`: L585
  (parse) and L1918 (the `>>8` above).

**Conclusion:** the high byte selects a programmer algorithm file. It is **not** a memory-class
code. `build_db.py` does **NOT** derive `electrical.type`, `algorithm` or `pinout` from it.
Classification uses **`type`**, **`protocol_id`**, **`pm_idx`** and **`flags`**. These are the
fields that the upstream implementation uses to classify a device.

### 2.2 Full high-byte census (659 unique DIP-parallel chips, INFOIC2PLUS filter)

`[VERIFIED: full local parse of infoic.xml @ a8efaedc, with the build_db.py filter
(24–32 pin, no SMD, no serial, type∈{1,4})]`

| variant hi | count | (type, protocol_id) it occurs with | algo_table family (proto) |
|-----------|-------|----------------------------------------|---------------------------|
| 0x11 | 73 | (1,0x08) | ROM32P |
| 0x12 | 4 | (1,0x08) | ROM32P |
| 0x13 | 7 | (1,0x08) | ROM32P |
| 0x14 | 27 | (1,0x08) | ROM32P |
| 0x31 | 41 | (1,0x07) ×40, (1,0x34) ×1 (X88C64P, skipped) | ROM28P / GEN_ |
| 0x32 | 56 | (1,0x07) | ROM28P |
| 0x33 | 44 | (1,0x07) | ROM28P |
| 0x34 | 9 | (1,0x04), DataFlash, skipped by the KNOWN_PROTOCOLS gate | AT45D |
| 0x37 | 3 | (1,0x07) | ROM28P |
| 0x3A | 12 | (1,0x0B) | ROM24P |
| 0x3B | 10 | (1,0x0B) | ROM24P |
| 0x41 | 69 | (1,0x07) ×45, (4,0x07) ×14, (4,0x28) ×10 | ROM28P / ROM28P_2 |
| 0x43 | 24 | (1,0x0B) ×19, (4,0x0B) ×3, (4,0x27) ×2 | ROM24P |
| 0x44 | 17 | (1,0x0D) | EE28C32P |
| 0x50 | 24 | (4,0x0E) ×12, (4,0x29) ×12 | RAM32 |
| 0x51 | 12 | (4,0x0E) ×4, (4,0x29) ×8 | RAM32 |
| 0x70 | 39 | (1,0x06) | W29F32P |
| 0x71 | 119 | (1,0x06) | W29F32P |
| 0x75 | 25 | (1,0x05) | F29EE |
| 0x77 | 2 | (1,0x05) | F29EE |
| 0x79 | 2 | (1,0x10) | 28F32P |
| 0x7A | 23 | (1,0x10) | 28F32P |
| 0x7B | 4 | (1,0x10) | 28F32P |
| 0x7C | 2 | (1,0x10) | 28F32P |
| 0x80 | 3 | (1,0x10) | 28F32P |
| 0x93 | 2 | (1,0x11), FWH, not possible on RURP, skipped | FWH |
| 0xE2 | 6 | (1,0x08) ×5, (4,0x07) ×1 (M48T08) | ROM32P |

**How to read the table:** each high-byte value stays inside one protocol family (the algo_table
column). The value is a sub-variant inside a protocol (the `algo_number` suffix). It is NOT a type,
algorithm or pinout code that applies across protocols. The pattern in the table comes from the
protocol family, not from a separate meaning.

### 2.3 The two collision cells (why the high byte cannot be the classifier)

These two cells are the FM1608 and (removed) X88C64 cases. They show that classification cannot use the high
byte:

- **`hi = 0x41`** holds `(1,0x07)` real 28C EEPROMs **and** `(4,0x07)` FRAM/NVRAM parts. Both have
  the same variant `0x4126`. FM1608 (type=4) and AT28C64 (type=1) have **the same `variant`**. The
  discriminator is **`type`** (4 or 1).
- **`hi = 0x31`** is the 27512 EPROM family (variant `0x3110`). X88C64P was the only `(1,0x34)`
  entry, with variant `0x3100`. **`protocol_id`** (0x34) separated it from the EPROMs, not the high
  byte.

**Do not branch `classify()` on `variant >> 8`.** That rule fits by coincidence. It fails as soon
as FM1608 and AT28C64 (shared `0x4126`) need a different `electrical.type`. Use
`type`/`proto`/`pm_idx`/`flags`.

---

## 3. The catalog URL in `build_db.py`

- `CHIP_CATALOG_URL` in `build_db.py` gets the latest `infoic.xml` of the upstream default branch
  (`-/raw/HEAD/`). Review the database diff before you commit it.
- An upstream comment can hold `--`, which XML does not allow in a comment. `build_db.py` drops
  each comment before it parses the file. A comment carries no data.
- A field of `tools/chip_overrides.json` whose value the decode already gives changes nothing.
  The generator prints a `REDUNDANT:` line for it. Remove that field, and the row when it has no
  field left.

---

## 4. Protocol 0x34 (XICOR X88C64P) removed

Protocol `0x34` and its one chip, X88C64P, were removed (henols/firestarter#224). The part has an
8051 multiplexed bus, and the RURP hardware cannot drive it. `0x34` is not in `KNOWN_PROTOCOLS`, so
the generator WARN-skips any row with this `protocol_id`, and the firmware sends an unknown
protocol to its fail-closed not-implemented handler.

---

## 5. FM1608 identity (the row reads SRAM)

**Ground-truth tuple** `[VERIFIED: infoic.xml INFOIC2PLUS @ a8efaedc]`:

```
FM1608: type=4  protocol_id=0x07  variant=0x4126  flags=0x00000000
        voltages=0x0100  pin_map=0 (pm_idx=0)  size=0x2000
```

`type == 4` (`MP_SRAM`, `[VERIFIED: upstream constants header#L70 @ a8efaedc]`) is the signal for the
FRAM/NVRAM class. The variant is **not** that signal. For type=4 chips, the classifier writes
`algorithm = 0x28` (decimal 40, `SRAM_STD`) and pinout `DIP28_6264`.

**The 28-pin SRAM pin map comes from the address width.** `sram28_key()` gives `DIP28_6264` to a
part of 13 address bits or less and `DIP28_28C256` to a larger one. Pin 26 is A13 on a 62256 and
CS2 (active high) or NC on a 6264, and pin 1 is A14 or NC. infoic has no other field that tells
them apart: FM1608 and FM1808 share variant `0x4126` and `pin_map` 0, and map 0 carries no
connectivity. `DIP28_6264` holds pin 26 high (`static-high-pins`). Before, the pin was off the bus
and sat low, which deselects a 6264, W2464 or M48T08. The 32-pin pin-31 arm uses the same width
rule: PGM up to 18 address bits, A18 above.

The row reads `electrical.type: "SRAM"`, not `"FRAM"`:

- An earlier cosmetic `SRAM → FRAM` relabel for this row is gone.
- Each host site treats `SRAM` and `FRAM` the same.
- The Ramtron SRAM-class siblings of FM1608 (`FM1208`, `FM16W08`, `FM1808`, `FM18L08`) read `SRAM`.

Because the row is `SRAM`, it gets the SRAM single-rail rewrite in `build_db.py`:

```python
if _etype == "SRAM": chip_entry["electrical"]["vcc_mv"] = chip_entry["electrical"]["vdd_mv"]
```

`vcc_mv` is therefore 5000, not the raw decoded 3300. This agrees with `vdd_mv` and with the
Ramtron siblings.

Old notes sometimes say "FM1608 0x40". That mixes decimal 40 and hex 0x28. The true identity is
`proto 0x07 + type 4 + variant 0x4126`. The classifier uses `type` and writes
`algorithm = 40 (0x28)`.

---

## 6. Gaps (documented, never guessed)

- **No high-byte value is a classification gap.** `database.c#L1918` resolves each high-byte value
  in the §2.2 census as the `algo_number` (T56/T76 algorithm-file suffix). Classification does not
  need any of them, because `electrical.type`, `algorithm` and `pinout` come from
  `type`/`proto`/`pm_idx`/`flags`. No high-byte value is a guess.
- **2516 and 2532 are NOT a decode gap.** They are real 24-pin UV-EPROMs that `infoic.xml` does not
  list at all. This is a different problem from a field that the generator cannot decode.
- `tools/extra_chips.json` supplies them, as full rows under the manufacturer (§14).
- `build_db.py` merges `EXTRA_CHIPS_FILE` into `complete_db` in `main()`, **after** the
  `infoic.xml` decode loop and **before** the JSON write. The supplement records do not go through
  `classify()` or `resolve_pinout_key`. They arrive fully specified.
- 2532 uses the non-JEDEC `DIP24_2532` pinout (VPP = pin 21). This is different from `DIP24_2732`.

---

## 7. Sources

- upstream `src/database.c` @ a8efaedc: `variant>>8 = algo_number` (L1918), `algo_table` (L334),
  variant parse (L585).
- upstream constants header @ a8efaedc: `MP_MEMORY=0x01 … MP_SRAM=0x04` (L67-74).
- `infoic.xml` @ a8efaedc: INFOIC2PLUS survey of 659 unique DIP-parallel chips, and the FM1608 and
  X88C64P ground-truth tuples.

---

## 8. `pulse_delay` unit

**Result: raw `pulse_delay` is microseconds for all protocols.** Also, `infoic.xml` often holds a
family default, not a value for each part.

**What `interpret_timing` does** `[VERIFIED: build_db.py interpret_timing()]`:

- It parses raw `pulse_delay` as hex and returns it as microseconds, with no multiplier, for
  `proto_id in (0x07, 0x08, 0x0B)`.
- It returns `0` for all other `proto_id` values, including `0x0D`. The test is exact equality, not
  a range.
- The caller passes the `proto_id` that `classify()` returns. `classify()` promotes some 5V-EEPROM
  rows to `0x0D`. Such a row ships `pulse_duration_us: 0`, not its raw upstream value. The raw
  `pulse_delay` field does not change. Only the branch of `interpret_timing` changes.

**The positive match.** `FUJITSU/MBM27C4001` has raw `pulse_delay=0x0064` (100). Its datasheet
(page 8, AC CHARACTERISTICS) gives Programming Pulse Width `tPW` min 95, typ **100**, max 105 µs.
The front page says *"Fast programming: 0.1ms pulse"*. Raw `0x0064` read as 100 µs is exactly the
typical value, in the unit of the datasheet.

**The value is not per part.** The `infoic.xml` of `a8efaedc` has **675** `<ic>` entries with `proto_id`
0x07 or 0x08, before the DIP filter. Of these, **462** (68.4%) have raw `pulse_delay=0x0064` (100).
Two Fujitsu parts share that raw value but have different datasheet values:

- `FUJITSU/MBM27C4001`: 100 µs (see above).
- `FUJITSU/MBM27C1001`: 500 µs, from the AC CHARACTERISTICS table of its datasheet.

One raw input cannot decode to two different values for two parts. The 462 rows therefore carry a
family default from upstream, not a measurement for each part.

**No single multiplier fits.** The raw values go from `0x0001` (1) to `0x2710` (10000), four orders
of magnitude. A multiplier that maps 100 → 500 (×5) also maps 10000 → 50000 and 1 → 5. No EPROM
datasheet gives a 5 µs program pulse. Plain microseconds is the only reading that fits all values,
and `MBM27C4001` confirms it exactly.

**What `pulse_duration_us` means on the wire** `[VERIFIED: firestarter_fw src/proms/eprom.cpp,
src/proms/eprom_params.cpp, include/eprom_params.h]`. This tells you which datasheet number to
record when a datasheet gives two:

- The firmware runs a loop that verifies after each pulse. It does not send one fixed pulse.
- `handle->pulse_delay` is the program pulse width for each byte, in µs. The firmware applies it up
  to `max_pulses` times (25 for protocols `0x07`/`0x08`), with a verify after each pulse.
- A `0x07`/`0x08` row with `programming.fast_algorithm` (`tools/fast_algorithm.json`, or the row in
  `tools/extra_chips.json`) gets the pulse count and the overprogram pulse of its datasheet
  algorithm: one pulse of factor × X × `pulse_delay` after a byte verifies at pulse X
  (`eprom_rows.ALGORITHMS`). A row without it gets no overprogram pulse.
- Record the **initial** programming pulse width (`tPW`) of the fast algorithm. Do not record a
  conventional single-shot width.
- For `FUJITSU/MBM27128`, that is the Quick Pro value of 1000 µs (`TPW = 1 ms ± 50 µs`, datasheet
  Figure 3). It is not the conventional 50 ms single-shot pulse on the page before it.
- For `NEC/UPD27128` and `NEC/UPD27256`, that is the high-speed value of 1000 µs
  (`tPW = 1 ms ± 5%`, data book pages 9-6 and 9-10). For the µPD27128 it is not the conventional
  50 ms pulse in the same table.
- For the `HITACHI/HN27C101G` row, that is the High Performance Programming value of 200 µs
  (`tPW = 0.2 ms ± 5%`, data book pages 587 and 590). For `HITACHI/HN27C4001G` it is 50 µs
  (`tPW` typ 50.0 µs, PDF page 7). For `PTC/PT28C020` it is the typical pulse of 10 µs (PDF page 1).
  The three NEC rows `UPD27C1001A`, `UPD27C2001` and `UPD27C4001` decode to 100 µs, which is the
  datasheet `tPW` typ of 0.1 ms.
- For `NM27C020` it is the Turbo Programming value of 50 µs (`tPW` typ 50 µs, PDF page 7). The
  `FAIRCHILD` and `NSC` rows both use it. The `FAIRCHILD` upstream row also lists `NM27LV020` and
  `NM27P020`, which have no datasheet. The override entry splits `NM27C020` into a row of its own,
  so the other two names keep the decoded 100 µs.
- The overprogram pulse `tOPW` of the datasheet is a multiple of this width. Only a row with
  `programming.fast_algorithm` gets it.

**Empty input fails closed.** A missing or unparseable `pulse_delay` raises an error. It does not
default to `0`. The message is:

```
chip with protocol {protocol_id:#04x} has unparseable pulse_delay {raw_hex!r} — refusing to default to 0 us
```

No shipped row reaches this branch. The only test of the branch is
`tests/test_build_db_interpret_timing.py`, with synthetic input.

Related rows in `tools/chip_overrides.json`: `FAIRCHILD/NM27C020`, `FUJITSU/MBM27128`,
`FUJITSU/MBM27C1000`, `FUJITSU/MBM27C1001`, `HITACHI/HN27C101G`, `HITACHI/HN27C4001G`,
`NEC/UPD27128`, `NEC/UPD27256`, `NSC/NM27C020`, `PTC/PT28C020`.

---

## 9. The voltage word: the two nibbles and the VPP byte select a programmer rail index, not a chip requirement

**Result:** the two nibbles and the VPP byte of the `voltages` word select a programmer rail
index. They do not give a chip requirement. The decoded value names the slot in the internal DAC
table of the programmer model that drives the pin. It does not copy the datasheet value of the part.

### 9.1 What the decode does

`[VERIFIED: build_db.py, the _d_vpp_mv / _d_vcc_mv / _d_vdd_mv assignment immediately after
classify()]`. Three lookups read the same 16-bit `voltages` word:

- `_d_vpp_mv` reads the low byte. It first tries an exact match on the two keys with a non-zero low
  nibble, `0xF1` and `0xF2`. Then it masks with `& 0xF0` and looks up `VPP_MV`, with default `0`.
- `_d_vcc_mv` reads bits 11-8. It looks up `VCC_VOLTAGES`, with default `5000`. A VCC below
  4.5 V in the low nibble of the VPP byte replaces it (§9.6).
- `_d_vdd_mv` reads bits 15-12. It looks up `VCC_VOLTAGES`, with default `5000`.

Each table has a `[VERIFIED: upstream <file>#<lines> @ a8efaedc — <array>[]]` marker. The marker
names the upstream C array that the table copies.

### 9.2 The two tables

**`VPP_MV`** comes from the upstream `xg_vpp_voltages[]` `[VERIFIED: database.c#L161-L170 @
a8efaedc]`:

- It is a strict superset of `tl866ii_vpp_voltages[]`, with no conflict.
- The sixteen indices that `tl866ii_vpp_voltages[]` has are the same in both tables, byte for byte.
- `xg_vpp_voltages[]` adds exactly `0xF1` (25000 mV) and `0xF2` (21000 mV).
- The decode matches these two on the full low byte before the `& 0xF0` mask, so they do not
  collapse onto `0xF0`.

**`VCC_VOLTAGES`** comes from `xg_vcc_voltages[]` `[VERIFIED: database.c#L182-L190 @ a8efaedc]`:

- It is a strict superset of `tl866ii_vcc_voltages[]`, with no conflict.
- The six indices `0x00`-`0x05` are the same in both tables, byte for byte.
- `xg_vcc_voltages[]` adds nine more (`0x06`=1800 … `0x0E`=6250).

Both tables complete one encoding. Different upstream tables implement it to different depths. The
decode never uses `tl866a_*`. That is a different encoding. It conflicts on 4 of 6 shared VCC
indices and on 8 of 8 shared VPP indices.

**A wrong citation, now removed.** `VCC_VOLTAGES` and the `_VCC_MARGIN_RAIL_MV` block below it
carried the same marker, `[VERIFIED: upstream database.c#L130-L135 @ a8efaedc —
tl866ii_vcc_voltages[]]`. At `a8efaedc`, lines 130-135 are `tl866a_vpp_voltages[]` and the
start of `tl866a_vcc_voltages[]`. `tl866ii_vcc_voltages[]` is at L154-L159, and
`xg_vcc_voltages[]` is at L182-L190. Both copies named the wrong table and the wrong lines. Both are
deleted. This section holds the correct provenance.

### 9.3 The twelve rows at vdd index `0x06`

Twelve rows have voltage word `0x64xx`: seven EXEL, three ST and two SGS-THOMSON 28C-class parts.
With the completed table they decode to 1800 mV. A 1.8 V program rail is not credible for a 28C-class
parallel EEPROM. Twelve rows in `tools/chip_overrides.json` replace the value.
Index `0x06` stays in the table.

- Ten rows are 5 V parts and get `vdd_mv: 5000`. Seven of them cite a vendored datasheet that
  gives 5 V-only operation, including write: `EXEL/XL2804A` (`44/XL2804A.pdf`), `EXEL/XL2816A`,
  `EXEL/XLE28C16B`, `EXEL/XLE28C64B`, `EXEL/XLE28C256` (`48/XL2816A.pdf`, `48/XL28C16B.pdf`,
  `48/XL28C64B.pdf`, `48/XL28C256.pdf`), and `ST/M28C64` and `SGS-THOMSON/M28C64`
  (`48/M28C64.pdf`, 4.5-5.5 V). The paths are under `datasheets/Memory_Datasheets/`.
- `EXEL/XL2804A` also holds `vcc_mv` at 5000: its datasheet gives VCC 5 V ± 5 % (page 4), and
  the decoded 5500 is above that range. The other rows keep 5500. The `XL2816A` row also carries
  the `XLE28C16A` and `XLS28C16A` names, and the XL28C16A datasheet gives 5 V ± 10 %.
- No datasheet was found for `EXEL/XLE2865A`, `EXEL/XLE28C64A` and `ST/M28LV64`. `ST/M28LV64` is a low-voltage part, so its 5000 makes no claim about the part.
- The two `M28C64-xxW` rows (`ST`, `SGS-THOMSON`) are the 2.7-3.6 V variant of `48/M28C64.pdf`.
  Their entries give `vdd_mv: 3300`, the same value as their `vcc_mv`.

**The VPP byte gives the same kind of value.** `W27E257` has VPP index `0x80`, which decodes to
13500 mV. Its datasheet (`datasheets/W27E257.pdf`, Revision A3, page 7) gives a program voltage of
11.75-12.25 V, and 14 V (VPE) only for erase. The `WINBOND/W27E257` row in
`tools/chip_overrides.json` holds 12000 mV.

Six `0x08` rows have the same kind of VPP value. Their datasheets are in
`datasheets/Memory_Datasheets/47/`:

- `NEC/UPD27C1001A`, `NEC/UPD27C2001` and `NEC/UPD27C4001` decode to 12000 mV. The datasheets give
  VPP = 12.5 V ± 0.3 V, so the decoded value is below the minimum. The entries hold 12500 mV.
- The `HITACHI/HN27C101G` row and `HITACHI/HN27C4001G` decode to 13000 mV. The datasheets give
  VPP = 12.5 V ± 0.3 V, and the HN27C101G datasheet says that VPP must not exceed 13 V including
  overshoot. The entries hold 12500 mV.
- `PTC/PT28C020` decodes to 12000 mV. The datasheet gives a 12.75 V programming voltage. The entry
  holds 12750 mV.

**Nine 32-pin `0x08` rows.** The datasheets in `datasheets/Memory_Datasheets/47/` give a program
VPP that the decoded rail index does not hold. One row in
`tools/chip_overrides.json` for each holds the datasheet VPP (mV). The datasheet program VCC is given
for reference; only `WSI/WS27C010L` overrides it:

| Row | VPP decoded → datasheet | Program VCC decoded, datasheet |
|---|---|---|
| `AMIC/A27020` | 12000 → 12250 | 5000, 5.25 V ± 0.25 V |
| `CYPRESS/CY27C010,CY27H010` | 12000 → 12500 | 5500, 6.0-6.5 V |
| `EON/EN27C010` | 12000 → 12750 | 5500, 6.25 V |
| `HOLTEK/HT27C010`, `HT27C020`, `HT27C040` | 12000 → 12500 | 5500, 6.0 V ± 0.2 V |
| `OKI/MSM27C201`, `MSM27C401` | 12000 → 11500 | 6500, 6.25 V ± 0.25 V |
| `WSI/WS27C010L` | 13000 → 12750 | 5500 → 6250, 6.25 V ± 0.25 V |

The shield supplies a fixed 5 V VCC, so the program VCC of a row changes only the elevated-VCC
warning, not the programming voltage.

The library has no CY27C010 sheet. That name shares the row with CY27H010, so the row cannot be
split, and it takes the lowest CY27H010 VPP (12.5-13 V gives 12500 mV).

### 9.4 The evidence

**The positive match.** Five datasheets give a program VCC of 6.0 V ± 0.25 V. Three are Fujitsu:
`MBM27128`, `MBM27C1001` and `MBM27C4001`. Two are NEC, from one data book extract: `UPD27128`
and `UPD27256`.

- All five rows decode to vdd index `0x04`. `VCC_VOLTAGES` maps that index to 5500 mV.
- `tools/chip_overrides.json` holds each row at the datasheet value, 6000 mV.
- Two Hitachi rows also decode to index `0x04`. The `HN27C101G` datasheet gives 6.0 V ± 0.25 V
  (6000 mV), and the `HN27C4001` datasheet gives 6.25 V ± 0.25 V (6250 mV). Their entries hold
  those values.
- The model rail at index `0x05` (6500 mV) is nearer to the datasheet band than index `0x04`.
  This shows again that the index selects a model slot and does not follow the datasheet value.

**The rival reading fails: the index is not a chip requirement.** The same index gives different
volts on different programmer models:

- VPP index `0x00` is 12 V on the TL866-II (`tl866ii_vpp_voltages[]`) and 12.5 V on the TL866A
  (`tl866a_vpp_voltages[]`).
- VPP index `0x20` is 9.5 V on the TL866-II and 21 V on the TL866A.

A chip requirement cannot change with the programmer model. Only a slot in a model table can. The
upstream comment says this `[VERIFIED: database.c#L125-L126 @ a8efaedc]`:

> "These are not raw DAC output values, but rather indices into internal lookup tables
> defined in the firmware."

Cite lines 125-126. Line 123 of the same comment block reads
`* The Vcc and Vpp settings are linked through the 'voltages'`. It is not the quoted sentence.

**The arithmetic.** The band of the five datasheets is 5.75-6.25 V. The two nearest model
rails are `VCC_VOLTAGES[0x04]` = 5500 and `VCC_VOLTAGES[0x05]` = 6500. Neither 5.5 V nor 6.5 V is
inside 5.75-6.25 V. The field cannot hold the datasheet value, so it does not record it. It records
the nearest rail that the model can drive.

**Saturation at the model maximum.** 28 rows have VPP low byte `0xF0`, which decodes to 18000 mV.
That was the largest `VPP_MV` entry before the table was completed, and it is the TL866-II VPP
maximum. The group includes all eight NMOS 2716/2732 rows and `MBM27128`. A community report
(issue #71) measured that `MBM27128` needs 21 V. 28 rows sit on the model maximum, and some need
more. The field records what the model can select, and it clamps there.

**The edge case and the dead branch.** `xg_vpp_voltages[]` has two indices above `0xF0`:
`0xF1` = 25000 and `0xF2` = 21000.

- These are the same two values as the NMOS 2716/2732 rows of `tools/chip_overrides.json`. Those
  values come from the part datasheets, not from this table.
- No filtered row has `0xF1` or `0xF2` today. A regeneration with the completed table gives the
  same database, byte for byte.
- No test can reach either branch until upstream adds an `infoic.xml` row with one of these low
  bytes. The code is real and reachable, but no chip reaches it.
- This is a false lead: a 25 V or 21 V value that the table can decode. The saturation pattern above
  is the real evidence for the result of this section.

**The silent fallback.** All three lookups use `.get(idx, default)`. The generator uses the default
for an unmapped index and does not stop the build. No check reports a new unmapped index. Today, no
row in the 767-row filtered population reaches a default. A later `infoic.xml` update with a new
index would use the same fallback, with no message.

**The `vdd < vcc` predicate.** Decoded vdd below decoded vcc selects exactly 28 rows. 373 rows
have the two equal, and 366 rows have vdd greater. 28 + 373 + 366 = 767, the full filtered
population. `build_db.py` does not assert this predicate at build time. These counts were measured
before §9.6. The VPP-byte VCC moves four 3 V rows (28LV64A, M28LV64 and the two M28C64-xxW rows)
out of the group. The `EXEL/XL2804A` override (§9.3) holds its `vcc_mv` at 5000 and moves one
more row out, so the shipped database has 23 rows with `vdd_mv < vcc_mv`, all at 5500.

### 9.5 Limits

- **The datasheet evidence is n = 5, from two manufacturers: three Fujitsu and two NEC parts.**
  This document makes no claim that the 6.0 V ± 0.25 V value applies to other manufacturers at the
  same index.
- **This document makes no claim about the 163 other rows at vdd index `0x04`.**
  `VCC_VOLTAGES[0x04]` = 5500 is the index of the seven datasheet-cited rows (the five above and
  the two Hitachi rows) before their override. 163 more rows decode to that index. Six of them
  are in the nine-row table of §9.3. `WSI/WS27C010L` holds its datasheet value. The datasheets of
  the other five give a higher program VCC, and their rows keep the decoded value. Nobody has
  examined the other 157 yet. Each needs its own datasheet.
- **The result does not say that the value of a row is correct.** It says what the field is: a
  programmer rail index. It does not say that a decoded or overridden voltage is right for a part.
- **The low nibble of the VPP byte is not a flag field.** An earlier version of this section read
  it as option flags. §9.6 shows that it is a VCC index.
- Upstream names two powerdown bits: `LAST_JEDEC_BIT_IS_POWERDOWN_ENABLE` and
  `POWERDOWN_MODE_DISABLE` `[VERIFIED: upstream constants header#L84-L85 @ a8efaedc]`. They are at bits 12 and 13,
  in the **vdd** nibble, not in the VPP byte. Their comment limits them to the ATF20V10C/ATF16V8C
  PLD variants, which the `type in {1, 4}` filter excludes. The same bits mean different things in
  different part families. This is a second example of the result of this section.

Sources: `tools/chip_overrides.json` rows `FUJITSU/MBM27128`, `FUJITSU/MBM27C1001`,
`FUJITSU/MBM27C4001`, `HITACHI/HN27C101G`, `HITACHI/HN27C4001G`, `NEC/UPD27128`, `NEC/UPD27256`
and the twelve `0x06` rows.
`database.c#L125-L126`, `database.c#L161-L170`, `database.c#L182-L190` and `upstream constants header#L84-L85`,
all @ a8efaedc.

### 9.6 The low nibble of the VPP byte is a VCC index

**Result:** when the VPP byte is below `0xF0`, its low nibble is an index into
`xg_vcc_voltages[]`. On a 3 V part it names the operating VCC. The vcc nibble (bits 11-8) does
not: on most of these rows it is `0x0` (5 V).

**The upstream use.** the upstream implementation sends the nibble to the T48/T56 as a byte of its own
`[VERIFIED: t56.c#L202-L207 @ a8efaedc]`:

```c
if ((device->voltages.raw_voltages & 0xf0) == 0xf0) {
        msg[22] = (uint8_t)device->voltages.raw_voltages;
} else {
        msg[21] = (uint8_t)device->voltages.raw_voltages & 0x0f;
        msg[22] = (uint8_t)device->voltages.raw_voltages & 0xf0;
}
```

`t48.c#L275-L280` is the same. A VPP byte of `0xF1` or `0xF2` is a whole-byte VPP index, so it has
no VCC nibble. Upstream gives `msg[21]` no name.

**The evidence.** The census of the nibble over the INFOIC2PLUS `type 1/4` rows:

| Nibble | `VCC_VOLTAGES` | Names that carry it |
|---|---|---|
| `0x1` | 3300 | AT28LV/BV, AT29LV/BV, AT49LV/BV, SST29LE/VE/VF, SST39VF, AM27LV, MX27L, DS12xxW "(RW3.3V)", BQ401xLYMA "(RW3.3V)" |
| `0x6` | 1800 | SST39WF, AT25SL |
| `0x8` | 3000 | SST39VF040, AT45DB |
| `0x9` | 1200 | names that end in "(VCC=1.2V)" |
| `0x4`, `0xa`, `0xb` | 5500, 4750, 5250 | DS1225, AT29C040, W29C040, DS1220: 5 V parts |

The names agree with the index on every 3 V and 1.8 V group. The last row is the counter-evidence:
on a 5 V part the nibble names a 5 V-class rail, not the operating VCC.

**The decode.** `vpp_byte_vcc_mv()` reads the nibble. If its value is below `SHIELD_MIN_VCC_MV`
(4500), it replaces the decoded `vcc_mv`. That happens in the decoded view, so a datasheet
override can still correct it. A 5V-class value leaves `vcc_mv` as decoded. The SRAM single-rail
rewrite (`vcc_mv = vdd_mv`) does not run on a row whose nibble names a low VCC, so DS1230W keeps
3300.

**The supply check.** The supply comes from the board, not from the shield: a 5 V Uno-class board
gives 5 V, and the MicroPetal Uno gives 5 V or 3.3 V by its VCC jumper. The firmware measures its
supply and sends it in the operation-setup ack. The host compares it with `vcc_mv` before the
operation starts: a chip below 4500 runs on a 3.3 V supply and is refused on a 5 V supply; a chip
at or above 4500 runs on a 5 V supply and is refused on a 3.3 V supply. The message names both
voltages. `--force` runs it anyway and prints a warning. In the shipped database 119 rows have a
VCC below 4500; the lowest is 3000.

**Limits.**

- The nibble is the only evidence for most of these rows.
- A wide-range part is refused on a 5 V supply even if it runs at 5 V, because the nibble names one nominal VCC and
  infoic has no maximum-VCC field. A vendored datasheet and an override entry restore such a row.
  Ramtron FM16W08, a wide-voltage (2.7-5.5 V) FRAM, is restored this way
  (`datasheets/FM16W08.pdf`, henols/firestarter#171). The other 3.3 V rows have not been checked
  against their datasheets for 5 V tolerance.

---

## 10. What the rails deliver, and the firmware routing decision

**Result:** `RURP_VPP_CEILING_MV = 25000` stays the refusal gate of the generator. It is a
theoretical regulator value. The shield delivers a smaller voltage at the socket. That measured
value is a routing ceiling in the firmware, not in the generator.

### 10.1 The generator ceiling

The ceiling is `VPP_MAX_MV = 25000` in the command frame (`command_frame.toml`). The generator
writes the decoded VPP as it is. `resolve_chip` refuses a chip whose `vpp_mv` is above the ceiling,
with strict greater-than, so the six rows at exactly 25000 resolve. The routing ceiling is in the
firmware (§10.3).

### 10.2 What was measured

One bench session, 2026-09-19, on one shield:

- The operator identified the shield by its silkscreen as **Rev 2.0**. `hw_revision` cannot tell
  Rev 2.0, **Rev 2.2** and the modified **Rev 0** apart. The identification comes from the
  operator, not from an instrument.
- The socket was empty. The pot was at maximum and did not move between readings. The meter read
  **socket pin 1** against board ground.
- `0x188` (`REGULATOR | VPE-DROP | P1`, the standard drop-resistor path) gave **17380 mV**.
- `0x088` (`REGULATOR | P1`, drop bit clear, VPE directly to pin 1) gave **22140 mV**.

The firmware held the rail with its own `while (!rurp_user_button_pressed()) delay(200);` loop at the
end of `dt_set_registers()`. The host disconnected before the loop started. No `firestarter`
command ran while a rail was held. A method that keeps the serial port open does not work: when the
port closes, DTR drops and the board resets, and the rail goes off before the reading.

**The monitor of the programmer.** Two one-second sampling windows ran, with the hidden `-t`
option: `firestarter vpp -t 1` and `firestarter vpe -t 1`. The rule, fixed before the windows
opened, was: take the last frame, unless the last three frames differ by more than one 100 mV step. Each window gave two identical frames.

- Drop-resistor monitor: **18700 mV** against the meter value of 17380 mV. Difference +1320 mV,
  **+7.59 %**.
- Direct-VPE monitor: **23900 mV** against the meter value of 22140 mV. Difference +1760 mV,
  **+7.95 %**.

Both values are inside the separately measured ratiometric ADC error of about 7.5 % (range
6.8–8.3 %). They agree with that figure but do not replace it. The operating rule stays: set a pot
target from a meter reading, never from the firmware value.

### 10.3 The routing decision in the firmware

`eprom_hv_route_mask` in `firestarter_fw/src/proms/eprom.cpp` makes the decision:

1. If `FLAG_VPE_AS_VPP` is set, it wins, with no table read. This is the manual override for the
   25 V NMOS parts and the manual-pot workflow.
2. An unresolved protocol fails closed toward the drop path.
3. Otherwise the function reads the `vpp_path` column of the protocol.
   `firestarter_fw/src/proms/eprom_params.cpp` gives `VPP_PATH_DROP_RESISTOR` to protocols `0x07`
   and `0x08`, and `VPP_PATH_DIRECT_VPE` to `0x0B`. A `VPP_PATH_DIRECT_VPE` row routes the
   undropped rail.
4. A `VPP_PATH_DROP_RESISTOR` row whose required `vpp_mv` is strictly greater than
   `RURP_VPP_DROP_PATH_MAX_DELIVERABLE_MV` also routes the undropped rail.

`eprom_check_vpp` calls `eprom_hv_route_mask` before it reads a voltage. Its acceptance window
therefore follows the routed rail.

The decision is in the firmware, and no host rule sets it. The host and the firmware ship on
different channels. A host at an old version, or with a threshold from a different shield, could
send a high-voltage rail to the wrong socket pin. No host module for this decision exists.

**Why the trigger is path capability, not the live reading.** `eprom_check_vpp` sends
`MSG_WARN_VPP_LOW` when the rail reads below 95 % of the required voltage. With the bench values,
a rule on the reading would miss almost all of the rows that need the new route:

- Required 18000 mV: the 95 % threshold is 17100 mV. The drop-path monitor reads 18700 mV, above
  the threshold, so there is no warning. The socket gets 17380 mV, which is 620 mV short.
- Required 21000 mV: the threshold is 19950 mV. The 18700 mV reading is below it, so the warning
  comes. These are the five drop-resistor rows at 21000 mV (`FUJITSU/MBM27128`, `NEC/UPD27128`,
  `NEC/UPD27256`, `HITACHI/HN482764`, `MITSUBISHI/M5L2764K`) whose shortfall (3620 mV) is larger
  than the monitor error of about +7.6 %.

A trigger on the ADC reading would miss nine of the fourteen drop-resistor rows in §10.5. The routing
therefore uses what the path can deliver at any pot setting. The ADC acceptance check does not
change. It calls `eprom_hv_route_mask`, so it checks the rail that the routing selected. A better
ADC calibration improves only the check. The routing does not depend on it.

### 10.4 A ceiling, not a threshold

The undropped route does not deliver a fixed voltage. It delivers the voltage that the pot sets.
`RURP_VPP_DROP_PATH_MAX_DELIVERABLE_MV` does not mean "a routed part gets 17380 mV". It means that
no pot setting makes the drop-resistor path go above 17380 mV. A part that needs more must use the
direct-VPE route.

One pot sets both rails. A part on the undropped rail still needs the pot near its own required
voltage. The firmware VPP window (−5 % / +500 mV) decides if the voltage is correct. If the pot is
not near enough, the first attempt on a newly routed part can stop with a hard error.

Before this change, `FLAG_VPE_AS_VPP` was the only route to the undropped rail other than the
`vpp_path` column. The comments in `eprom.cpp` (the resolution order of `eprom_hv_route_mask`) and
in `include/eprom.h` said so. Both comments now describe the ceiling comparison. The `eprom.h`
declaration says that the route comes from the `vpp_path` column "though not from that column
alone."

### 10.5 The classification

The filter is every row with `electrical.vpp_mv` at 18000 mV or more. The map is from
`programming.algorithm` to path, with the table in `eprom_params.cpp`. The result agrees with
`tests/test_vpp_rail_classification.py`:

- **34 rows**: **21 at 18000 mV, 7 at 21000 mV, 6 at 25000 mV**. All resolve.
- Fourteen rows are on the drop-resistor path: algorithm `0x07`, pinout `DIP28_2764`,
  `DIP28_27128` or `DIP28_27256`, `vpp-pin: [1]`.
- Twenty rows are on the direct-VPE path: algorithm `0x0B`, pinout
  `DIP24_2716`/`DIP24_2732`/`DIP24_2532`, `vpp-pin: [21]`.
- The measured drop-resistor ceiling of 17380 mV reaches **none** of the thirty-four. The nine
  rows at 18000 mV are 620 mV short. The five at 21000 mV (`FUJITSU/MBM27128`, `NEC/UPD27128`,
  `NEC/UPD27256`, `HITACHI/HN482764`, `MITSUBISHI/M5L2764K`) are 3620 mV short.
- With the routing change, all thirty-four use the direct-VPE route. The measured direct value of
  22140 mV at socket pin 1 covers all fourteen former drop-resistor rows. The smallest margin is
  1140 mV, for the five drop-resistor rows at 21000 mV.

| Path | Required VPP | Manufacturer | Part Number | Algorithm | Pinout | Reason |
|---|---|---|---|---|---|---|
| drop-resistor | 21000 mV | FUJITSU | MBM27128 | 0x07 | DIP28_27128 | Changed 2026-09-19 from its datasheet (Figure 3), 18000 → 21000, after issue #71. |
| drop-resistor | 21000 mV | NEC | UPD27128 | 0x07 | DIP28_27128 | Changed from its datasheet (NEC data book p. 9-6), 12000 → 21000. Below the 18000 mV floor before the change. |
| drop-resistor | 21000 mV | NEC | UPD27256 | 0x07 | DIP28_27256 | Changed from its datasheet (NEC data book p. 9-10), 12000 → 21000. Below the 18000 mV floor before the change. |
| drop-resistor | 21000 mV | HITACHI | HN482764,HN482764-3,HN482764-4,HN482764G,HN482764G-3,HN482764G-4 | 0x07 | DIP28_2764 | Supplement row (`tools/extra_chips.json`), `UNVERIFIED`. Not in `infoic.xml`. 21 V is on the vendored first page of its datasheet. |
| drop-resistor | 21000 mV | MITSUBISHI | M5L2764K,M5L2764K-2 | 0x07 | DIP28_2764 | Supplement row (`tools/extra_chips.json`), `UNVERIFIED`. Not in `infoic.xml`. VPP 21 V, VCC 6 V and the 1 ms fast-algorithm pulse are in the vendored datasheet. |
| drop-resistor | 18000 mV | FUJITSU | MBM27C128P | 0x07 | DIP28_27128 | Upstream decode. VPP low byte `0xF0` saturates at the largest table entry (18000 mV), the model maximum. Not a per-part value. |
| drop-resistor | 18000 mV | FUJITSU | MBM27C64 | 0x07 | DIP28_2764 | Upstream decode, `0xF0` saturation, as above. |
| drop-resistor | 18000 mV | HITACHI | HN27C64G | 0x07 | DIP28_2764 | Upstream decode, `0xF0` saturation, as above. |
| drop-resistor | 18000 mV | HITACHI | HN27C64FP | 0x07 | DIP28_2764 | Upstream decode, `0xF0` saturation, as above. |
| drop-resistor | 18000 mV | INTEL | 2764 | 0x07 | DIP28_2764 | Upstream decode, `0xF0` saturation, as above. |
| drop-resistor | 18000 mV | INTEL | 27128,D27128 | 0x07 | DIP28_27128 | Upstream decode, `0xF0` saturation, as above. |
| drop-resistor | 18000 mV | MITSUBISHI | M5M27C128 | 0x07 | DIP28_27128 | Upstream decode, `0xF0` saturation, as above. |
| drop-resistor | 18000 mV | NEC | UPD2764,UPD2764C,UPD2764D | 0x07 | DIP28_2764 | Upstream decode, `0xF0` saturation, as above. |
| drop-resistor | 18000 mV | TI | TMS2764 | 0x07 | DIP28_2764 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 25000 mV | INTEL | 2732,2732A,M2732,M2732A | 0x0B | DIP24_2732 | Changed from the Intel 2732 datasheet (`Memory_Datasheets/30/2732.pdf` p. 6), 18000 → 25000. This cite covers the 2732 and M2732 only. The 2732A and M2732A program at 21 V (`Memory_Datasheets/30/M2732A.pdf` pp. 3, 6), absolute maximum 22 V (`Memory_Datasheets/30/M2732A.pdf` p. 2, Table 2). henols/firestarter#413 tracks the 2732A and M2732A value. |
| direct-vpe | 25000 mV | INTEL | M2716,M2716M | 0x0B | DIP24_2716 | Changed from its datasheet (`Memory_Datasheets/47/M2716M.pdf` p. 6), 18000 → 25000. |
| direct-vpe | 25000 mV | SGS-THOMSON | ETC2716,M2716 | 0x0B | DIP24_2716 | Changed from its datasheet (`Memory_Datasheets/47/M2716.pdf` pp. 1, 6), 18000 → 25000. |
| direct-vpe | 25000 mV | ST | ETC2716,M2716 | 0x0B | DIP24_2716 | Changed from its datasheet (`Memory_Datasheets/47/M2716.pdf` pp. 1, 6), 18000 → 25000. |
| direct-vpe | 25000 mV | TEXAS INSTRUMENTS | 2516 | 0x0B | DIP24_2716 | Hardcoded in the supplement (`tools/extra_chips.json`), `UNVERIFIED`, no write proof. Not from the decode or the override file. |
| direct-vpe | 25000 mV | TEXAS INSTRUMENTS | 2532 | 0x0B | DIP24_2532 | Hardcoded in the supplement (`tools/extra_chips.json`), `UNVERIFIED`, no write proof. Not from the decode or the override file. `resolve_chip` refuses it: the shield drives its pin 18 (A11) as CE. |
| direct-vpe | 21000 mV | SGS-THOMSON | M2732A | 0x0B | DIP24_2732 | Changed from its datasheet (`Memory_Datasheets/30/M2732A.pdf` pp. 3, 6), 18000 → 21000. |
| direct-vpe | 21000 mV | ST | M2732A | 0x0B | DIP24_2732 | Changed from its datasheet (`Memory_Datasheets/30/M2732A.pdf` pp. 3, 6), 18000 → 21000. |
| direct-vpe | 18000 mV | AMD | AM2716 | 0x0B | DIP24_2716 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 18000 mV | AMD | AM2732,AM2732A | 0x0B | DIP24_2732 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 18000 mV | FAIRCHILD | NMC27C16 | 0x0B | DIP24_2716 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 18000 mV | FAIRCHILD | NMC27C16Q | 0x0B | DIP24_2716 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 18000 mV | FAIRCHILD | NMC27C32,NMC27C32E,NMC27C32EH,NMC27C32H,NMC27C32Q | 0x0B | DIP24_2732 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 18000 mV | FUJITSU | MBM2732,MBM2732A,MBM27C32,MBM27C32A | 0x0B | DIP24_2732 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 18000 mV | NSC | NMC27C16 | 0x0B | DIP24_2716 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 18000 mV | NSC | NMC27C16Q | 0x0B | DIP24_2716 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 18000 mV | SGS-THOMSON | ETC2732 | 0x0B | DIP24_2732 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 18000 mV | ST | ETC2732 | 0x0B | DIP24_2732 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 18000 mV | TI | TMS2716 | 0x0B | DIP24_2716 | Upstream decode, `0xF0` saturation, as above. |
| direct-vpe | 18000 mV | TI | TMS2732A | 0x0B | DIP24_2732 | Upstream decode, `0xF0` saturation, as above. |

The shipped constant, in `firestarter_fw/include/rurp_pinout.h`:

```
RURP_VPP_DROP_PATH_MAX_DELIVERABLE_MV = 17380
```

In words: the measured maximum of the drop-resistor path is **17.38 V** at socket pin 1. This is
for one Rev 2.0 shield, with the pot at maximum and the socket empty, in the bench session of
2026-09-19.

### 10.6 Limits

- **One shield, one session, one pot setting.** These values are for this Rev 2.0 board at maximum
  pot. They are not a specification, a fleet value or a tolerance band. Nobody measured the
  **Rev 2.2** board, and this document does not assume that it is the same.
- The modified **Rev 0** cannot give a monitor value: `hw_read_voltage` refuses on Rev 0, and
  `eprom_check_vpp` returns early there before it reads a voltage.
- **The monitor-to-meter difference combines instrument error and switch-path error.** This session
  cannot separate the two. The monitor commands set no socket-routing bit, but the meter reads at
  the socket through one. The separately measured ratiometric figure (about 7.5 %, range
  6.8–8.3 %) is the only value for the instrument alone. Both values here are inside that range.
  The operating rule stays: set a pot target from a meter reading, never from the firmware value.
- **The monitor wire format had whole volts and one tenths digit.** Each firmware value above is on
  a 100 mV grid, whatever its accuracy. Later firmware sends millivolts (`MSG_DATA_VPP_MV`,
  `MSG_DATA_VPE_MV`), so a new measurement is not limited to that grid.
- **Nobody measured the direct-VPE-to-pin-21 destination.** The twenty direct-VPE rows get VPE
  through `CTRL_VPE_ENABLE` to **pin 21**. This is a different pin from the socket-pin-1 value that
  this section uses. `CTRL_VPE_ENABLE` and `CTRL_VPP_P1_ENABLE` route to different pins. The
  comparison is an approximation. Nothing here shows that the six rows at 25000 mV are out of reach.
- **The classification test copies a firmware table that the host cannot read.** It finds a change
  on the database side only. If the firmware moves an algorithm to a different rail, this test still
  passes.
- **The two Texas Instruments supplement rows at a hardcoded 25000 mV are `UNVERIFIED`**, with no
  write proof. They do not come from the `infoic.xml` decode or from a datasheet-cited override.
- **The shortfall warning gap.** If a part needs more than the routed rail delivers, the only
  operator signal is the low-VPP warning of the firmware (`MSG_WARN_VPP_LOW_MV`, `eprom_check_vpp`).
  The warning names the measured rail and the required voltage, and the operation continues. Its
  trigger is a 5 % window on a reading that is about 7.6 % high. A real shortfall smaller than that
  combined margin can pass with no warning.
- **Nobody wrote to any of the thirty-four parts.** This section makes no claim that any of them
  now programs. It records what a rail delivers and what the firmware decides. It does not record a
  write result.

Sources: `firestarter_app/tools/build_db.py` (`RURP_VPP_CEILING_MV`),
`firestarter_fw/include/rurp_pinout.h` (`RURP_VPP_DROP_PATH_MAX_DELIVERABLE_MV`),
`firestarter_fw/src/proms/eprom.cpp` (`eprom_hv_route_mask`, `eprom_check_vpp`),
`firestarter_fw/include/eprom.h`, `firestarter_fw/src/proms/eprom_params.cpp` (the `vpp_path`
table for each protocol), `firestarter_app/tests/test_vpp_rail_classification.py` and
`firestarter_app/firestarter/diagnostic_report.py` (`_RAIL_READING_DISCLOSURE`).

---

## 11. Connectivity: `<maps>`, `nc_pins` and the address width

`infoic.xml` has a `<maps>` section of 121 `<map index="N">` records. `pm_idx` (the low byte of
`pin_map`) is the index into it, as the upstream implementation’s `get_pin_map()` uses it. Each record has a `<gnd>`
pin and a `<mask>`: the ZIF-40 pins the programmer connects for that map. A part sits top-justified
in the socket, so ZIF pin `z` in the lower half is chip pin `z - (40 - pin_count)`.
`bonded_chip_pins()` does this conversion. GND is not in the mask.

The generator uses the mask in these ways:

- **`nc_pins`.** The address pins of the row's pinout key that the mask leaves unbonded. Example:
  map 10 (27C010) leaves pin 30 unbonded, so the 27C010 rows on `DIP32_27C020` carry
  `nc_pins: [30]`. The field is omitted when it is empty, or when the map has an empty mask: map 0,
  the SRAM/NVRAM cluster, carries no connectivity.
- **The unbonded-pin gate.** If a control or data pin of the key (`ce-pin`, `oe-pin`, `rw-pin`,
  `pgm-pin`, `data-bus-pins`), or an address pin inside the chip's address width, is unbonded, the
  generator stops and writes nothing. This gate found `DIP32_28C512_EEPROM` putting WE on pin 30,
  which maps 9, 11 and 13 leave unbonded. That key is now `DIP32_28C040`, with WE on pin 31.
- **The width warning.** If the chip's address width, `(code_memory_size - 1).bit_length()`, is
  greater than the key's address lines, the generator prints a WARN. Today: the three 27011 rows
  (page-addressed; henols/firestarter#136).
- **The 0x10 VPP-pin rule.** The `0x10` handler of the firmware routes VPP to socket pin 1
  (`CTRL_VPP_P1_ENABLE`). A smaller part sits bottom-aligned in the socket, so socket pin 1 is chip
  pin 1 only on a 32-pin part. If a `0x10` row uses chip pin 1 of a 32-pin part as an address line
  inside its address width, it would take 12 V there. Only the SST28SF040 and SST28LF040/VF040
  rows match (henols/firestarter#154). Their pin map has no VPP pin, so the rows have no `vpp_mv`
  (§14), and the firmware refuses the `0x10` write and erase of a chip with no VPP. A read
  resolves. Whether 12 V reaches pin 1 depends on JP5, which the software cannot see, so no
  host rule refuses these rows. Map 13 under `0x10` holds only these rows.
  They are SuperFlash parts with A18 on pin 1 and WE# on pin 31, so the generator gives them
  `DIP32_SST39SF040`, the same key as the `0x06` rows on map 13.
- **The 0x10 WE# pin.** Every other `0x10` row (maps 5, 7, 9, 10, 11 and 12: the 28F256 to
  28F020 family) is on `DIP32_28F020`. It has 18 address lines or fewer, VPP on pin 1 and
  `rw-pin` on pin 31 (WE#). These rows were on `DIP32_STD`, which has no `rw-pin`. There, pin 31 was
  the unused A18 line, so it stayed low for every read and every status-register poll. With the
  rw line, the firmware holds WE# high for a read and low only for a command write. All six maps
  bond pin 31, so the unbonded-pin gate accepts the key.

- **The /RESET pin 1.** A `0x05`/`0x06` row whose map bonds chip pin 1 but whose part has 18
  address lines or fewer does not use pin 1 as A18. Pin 1 is then /RESET, which holds the part in
  reset while it is low (`AM29F002B.pdf` p.10, `AT49F002A.pdf` p.4, `W49F002U.pdf` p.3). The
  generator gives these rows `DIP32_29F002`, which holds pin 1 high (henols/firestarter#279).
  `resolve_pinout_key()` gets the bonded set from `main()` for this rule. At `a8efaedc` the rule
  selects exactly the 40 `variant_lo` `0x80` rows (Am29F002B, AT49F001/002, AT49BV001/002,
  A29001/002, AS29F002, HY29F002T, M29F002, MBM29F002, MX29F002/022, W49F002U, EN29F002A); the N
  parts (pin 1 NC) leave pin 1 unbonded. A map is an upper bound for its smallest member (below),
  so the rule could also select a part whose pin 1 is NC. Holding an NC pin high is harmless.

**`vpp-pin` is exempt from the gate.** Maps 5, 7, 9 and 11 omit pin 1, but the 28F256 to 28F020
rows on those maps use pin 1 for VPP. So the mask does not describe the VPP pin.

**A map is an upper bound for its smallest member.** One map index covers a family, so a pin that
only the larger members use shows as bonded for the smaller ones. Example: map 9 bonds pin 2 (A16)
for the 64K CAT28C512. That is why the host bounds the bus by size, not by the mask:
`get_bus_config()` keeps only the first `chip_address_width(memory-size)` address lines. Every
`nc_pins` entry lies beyond its chip's address width (checked over the shipped database), so this
bound also removes every unbonded pin from the bus, and it never shifts a line to another address
bit.


---

## 12. SRAM retention: `electrical.non_volatile`

`infoic.xml` has no flag for retention. Every `type="4"` (`MP_SRAM`) row has `flags=0x00000000`,
`chip_info=0x0000` and `config=NULL`, for a 62256 and for a DS1225 alike.

The `protocol_id` splits the `type="4"` rows into two groups. INFOIC2PLUS and INFOICT76 agree:

| `protocol_id` | Rows | Parts |
|---|---|---|
| `0x07`, `0x0B`, `0x0E`, `0x2F` | read/write | Only parts that keep their data: the `(RW)` rows of DS12xx and BQ40xx, all M48T/M48Z, FM1208/16xx/18xx FRAM |
| `0x27`, `0x28`, `0x29` | RAM test | Plain SRAM (6116, 6264, 62256, 628xxx, W24xxx), and the `(TEST)` row of each NVRAM |

`_SRAM_RAM_TEST_PROTOCOLS` in `build_db.py` holds the RAM-test set. The generator writes
`non_volatile` on each SRAM-class row, and on no other row:

- A read/write row is `true`.
- A RAM-test row is `true` only when the same part also has a read/write row. The generator
  compares the part names without their `@PACKAGE` and `(MODE)` suffixes, so `DS1225(TEST)` matches
  `DS1225(RW)`. A plain SRAM has no read/write row, so it is `false`.

**This is an observed split, not a documented meaning.** the upstream source does not name it: for
`MP_SRAM` it runs one generic RAM test (pinned upstream RAM test code), and
it gives no meaning to the protocol.

The shipped database has 76 SRAM-class rows: 13 `false` and 63 `true`. Each value was checked
against a manufacturer datasheet for the part family (2026-10-28):

- `true`: DS1220/1225/1230/1245/1249/1250 and BQ4010–4015 ("lithium energy source", "data
  retention in the absence of power"), M48T/M48Z ("non-volatile static RAM"), and
  FM1208/1608/16W08/1808/18W08/18L08 ("Nonvolatile Ferroelectric RAM").
- `false`: 6116, 6264, 62256, 61512, 628128, 628512 and the Winbond W24 SRAMs. These datasheets
  give only a powered data-retention mode, at VCC down to 2 V.

Two limits apply:

- Some aliases were checked through their family only: W2464, W24256, W24020/040/512,
  DS1245W/1249W/1250W, M48Z512Y/V and M48Z129Y.
- The field describes the selected row, not the chip in the socket. A DS1249 (256K x 8 NVRAM) used
  with the `628256` row reads `false`.

A new upstream row is not checked until someone checks it.

## 13. Other `infoic.xml` fields: what Firestarter uses

The generator selects 24–32 pin, non-SMD, non-serial rows of type 1 (memory) or 4 (SRAM)
from `INFOIC2PLUS`. A matching catalog row is not necessarily supported by Firestarter.

### 13.1 `flags`

| Bit | Firestarter behavior |
|---|---|
| `0x10` | Becomes `programming.can_erase`: the catalog lists an erase for the chip. `classify()` also uses it as an erase-related heuristic, not a reliable EEPROM-family marker. See §1 for pinout-based classification. The erase rule does not use it. |
| `0x20` | Becomes `programming.chip_id_check`. The host uses it to set the corresponding `info-flags` bit and to include entries with a numeric ID in reverse ID lookup. The numeric ID is carried separately from `chip_id`; a clear flag does not prove a chip has no ID. |
| `0x4000` | Becomes `programming.protect_off_before`. |
| `0x8000` | Becomes `programming.protect_on_after`. |

**The `0x0D` erase rule.** The firmware erase of `0x0D` is the datasheet Chip Erase (Chip Clear):
VH (12 V) on /OE, /CE low, a /WE pulse. The host sends it for every electrically erasable `0x0D`
row. The operator sets the rail and decides if the part can take it. The datasheets of the `0x0D`
rows give this result:

| `flags` of a `0x0D` row | Datasheets | Datasheet erase mode |
|---|---|---|
| `0x10` set, `0x4000`/`0x8000` clear | AT28C04, AT28C16, AT28C17, AT28C64, AT28PC64, Microchip 28C04A, 28C16A, 28C17A, 28C64A and UPD28C64 give the Chip Erase with /OE at 12.0 V +/- 0.5 V and rate /OE to 13.5 V (UPD28C64: 15 V) | Chip Erase |
| `0x10` set, `0x4000`/`0x8000` set | Not the same for all parts: AT28C64B gives only the /OE mode; UPD28C256, M28010 and AT28C040 give only a software erase code and rate /OE to VCC + 0.3 V or 6.5 V; AT28C256 and AT28C010 give both; M28256, X28C64 and X28C010 give neither | Chip Erase for AT28C64B, AT28C256 and AT28C010 only |
| `0x10` clear | No erase (CAT28C, Xicor X28 and X2864A, KM28C64). M28C64 gives the Chip Erase, but its row has no `0x10` | None, except M28C64 |

Do not use unverified bit correlations as programming rules. Check the manufacturer's datasheet
for the specific part before changing its behavior.

A row in `tools/chip_overrides.json` can set `electrical.type` when the datasheet
contradicts the `0x10` result. It can only change `EEPROM` to `UV-EPROM` or the reverse:
`SRAM` and `Flash/EEPROM` select other build paths and other firmware handlers, and
`build_db.py` refuses them. The algorithm does not change. One row has such an override:
`PTC/PT28C020` has `0x10` set, but its datasheet (`datasheets/Memory_Datasheets/47/PT28C020.pdf`)
names it an OTP part. The database has no OTP type, so the row is `UV-EPROM`, the EPROM-family type
without electrical erase.

### 13.2 Size fields

`page_size` describes the device write page in bytes. Transfer-block sizes in
`write_buffer_size` and `read_buffer_size` are not write-page sizes. For example,
AT28C64B has a 64-byte page and the catalog row has a 128-byte write buffer.
Check the datasheet for the exact model; CAT28C64B has a 32-byte page.

A promoted `0x0D` row does not get `page_size` from `infoic.xml`, so the firmware writes it with
its 64-byte floor. A part with a smaller real page would wrap inside the page. A row in
`tools/chip_overrides.json` can set `programming.page_size` (the decoded 0 means that none is
delivered). Two rows have one: CAT28C64B (32 bytes, `datasheets/CAT28C64B.pdf`) and
X2864AP (16 bytes, `datasheets/X2864A.pdf`, an extract of the Xicor 1985 Data Book). The other
DIP28_28C64 rows with a raw page of 16 or 32 have no vendored datasheet and keep the floor. Add
an override for one only from its datasheet.

### 13.3 Other fields

- `blank_value` is not used to configure Firestarter's blank check. If adding a device with
  a different erased value, verify the required behavior before enabling blank check.
- `chip_info` is not used by the generator to select a programming algorithm.
- A high bit of `0x80000000` in `protocol_id` does not identify a supported Firestarter algorithm.
- `chip_id` becomes `programming.chip_id_value`, from the INFOIC2PLUS record. A datasheet
  override can correct it. The AT29LV256 has one: its record gives the AT29C256 code 1F/DC, and
  its datasheet gives 1F/BC (`Memory_Datasheets/08/AT29LV256.pdf` p.4).

---

## 14. A row holds facts only

A database row holds only facts of the chip: `part_number`, `electrical`, `programming`,
`pinout` and `nc_pins` (`FACT_KEYS` in `build_db.py`). The generator writes no status, no
reason and no verification note, and it never changes a fact to express a policy (no
`algorithm` of 0). A row of `extra_chips.json` holds only these keys, and the generator refuses any other key.

The source files of `tools/` that change generated rows (`chip_overrides.json`,
`command_cycles.json`, `margin_mode.json`) and `no_dip_names.json` have the same shape as
`chip_database.json`: `{"MANUFACTURER": [row, ...]}`, manufacturers and part numbers sorted. A row
holds the `part_number` and only the fields that it sets, with their new values. Its `part_number`
is the `part_number` of the generated row, as `chip_database.json` gives it. In
`chip_overrides.json`, a `part_number` that holds some, but not all, of the names of an upstream
row is a row of its own, with the names in upstream order. A row of `no_dip_names.json` holds one
name and no field. A row that matches no generated row stops the build. A `margin_mode.json` row
holds `true` or `false`. A `false` row adds no field, and each protocol `0x07`/`0x08` row with an
ST chip ID (`0x20xx`) needs a row: the build stops without it.

**The refusals come from the facts.** `resolve_chip` refuses a chip only when the shield cannot do
the operation, and calculates each refusal from the row:

| Fact | Refusal |
|---|---|
| `algorithm` missing or 0 | no handler to dispatch to |
| `vpp_mv` above `VPP_MAX_MV` (25000) | the shield cannot make the voltage |
| CE or OE of `pinout` on another pin than the shield's CE/OE driver | the chip is not supported (27C301, TI 2532) |
| an address line inside the chip's width on the shield's CE/OE pin | the chip is not supported |
| fewer address lines in `pinout` than the size needs | the rest of the chip cannot be reached (27011) |

`info` shows the same reason on a `Cannot program:` line.

**`vpp_mv` is a fact only where the chip has a VPP.** A row has `vpp_mv` only when its protocol
drives a programming voltage (`PROGRAMMING_VPP_PROTOCOL_IDS`: `0x07`, `0x08`, `0x0B`, `0x10`).
When its pin map has a `vpp-pin`, the value is the decoded VPP. When it has none (the SST28 rows),
the value is 0, and the generator writes a `WARN:` line for each row with a VPP protocol and a
`vpp_mv` of 0 (`missing_vpp_warnings`). Every other row decodes VPP index `0x00` (12000 mV), the
same value on every 5 V row. That is not a voltage of the chip, so the generator omits it. The
host sends `vpp_mv` 0 for a chip with a 0 or no `vpp_mv`, and the frame accepts it. Each firmware high-voltage step refuses a
`vpp_mv` of 0 (`mem_util_refuse_missing_vpp`). The `0x0D` chip-ID step measures its rail against
the datasheet A9 identification voltage, 12 V, a firmware constant.

## 15. Names whose datasheet gives no DIP package

`infoic.xml` files a part name without an `@PACKAGE` suffix as the DIP package, beside the
`@PLCC32` and `@TSOP32` entries of the same part. The `package_details` field of that entry has no
SMD bit, so the DIP filter of `build_db.py` keeps it. For some names the datasheet
lists the packages of the part, and none of them is DIP. The ZIF socket of the shield takes DIP
parts only, so a row must not give such a name a DIP pinout.

`tools/no_dip_names.json` lists these names, one row each (§14). `build_db.py` removes each listed name from the alias list of the row
before it resolves the pinout. A row with no name left is not written, and the generator writes an
`INFO:` line for it. A name that matches no row stops the build.

The evidence rule: a name goes into the file only when its own datasheet
lists the packages of the part. Each other name keeps the package that `infoic.xml` gives. A name that is dropped is not a fact of a row, so the row holds no
package field and no status (§14).

## 16. Command-cycle addresses: `programming.unlock_addresses`

Protocol `0x06` sends its unlock and command cycles at 5555h/2AAAh. A part that compares only
A10–A0 in a command cycle (Am29F040B, A29040) reads both 5555h and 555h as 555h, and both 2AAAh and
2AAh as 2AAh. A part that compares more address bits ignores a cycle at the wrong pair:

| Parts | Datasheet | Bits compared | Pair |
|---|---|---|---|
| SST39SF040, AS29F002, AT49F002, W39F010 | — | A14–A0 | 5555h/2AAAh |
| SST29SF512, 010, 020, 040 | `Memory_Datasheets/14/SST29SF512-010-020-040.pdf` p.7 Table 4 | A14–A0 | 555h/2AAh |
| AMIC A29002T/U, A290021T/U | `16/A29002.pdf`, `16/A290021.pdf` p.11 | A11–A0 | 555h/2AAh |
| AMIC A29010 | `17/A29010.pdf` p.11 | A11–A0 | 555h/2AAh |
| AMIC A29512 | `17/A29512.pdf` p.12 | A11–A0 | 555h/2AAh |

`infoic.xml` has no field that tells the two groups apart: A29002T and AS29F002T have the same
protocol, variant (`0x7180`), flags and pin map. `tools/command_cycles.json` therefore gives the
pair for each such row (§14). The generator writes
`programming.unlock_addresses` `[1365, 682]` (555h, 2AAh) on the row. A row without the field uses
5555h/2AAAh. The file accepts only that pair, and only on an algorithm `0x06` row. A row that
matches no generated row stops the generator.

`convert_to_programmer` sets `FLAG_UNLOCK_555` (`0x800`) for a row with the field. The firmware
then sends the 5555h and 2AAAh cycles of the `0x06` sequences at 555h and 2AAh. The program data
cycle and the sector address of a sector erase do not change. On `0x05` the same bit has another
meaning (§17).

## 17. Boot block lockout: `programming.boot_block_lockout`

Some protocol `0x05` parts have two boot blocks, one in the first and one in the last 8 KiB or
16 KiB. A lockout command locks a block: it cannot be programmed or erased, and a lock on either
block disables the chip erase. No command unlocks it. In software product-ID mode a read of 00002h
gives the status of the lower block and a read 14 below the top gives the upper one: FFh locked,
FEh programmable. The Atmel datasheets give the upper address as FFFF2h; the address pins above
the top of the part do not exist, so it is the same byte.

A part without boot blocks defines only 00000h and 00001h in product-ID mode
(`Memory_Datasheets/08/AT29C256.pdf` p.10). `infoic.xml` has no field that tells the two groups
apart: every `0x05` row has the same variant (`0x7500`, except the 28-pin map), flags, `chip_info`
and config, and the chip ID has the same form. `tools/boot_block_lockout.json` therefore names
each row with boot blocks:

| Row | Datasheet | Blocks |
|---|---|---|
| ATMEL AT29C010A | `AT29C010A.pdf` p.4 | 2 × 8 KiB |
| ATMEL AT29C020 | `Memory_Datasheets/09/AT29C020.pdf` p.3, p.4 | 2 × 8 KiB |
| ATMEL AT29C040A | `Memory_Datasheets/09/AT29C040A.pdf` p.4 | 2 × 16 KiB |
| WINBOND W29C020, W29C020C, W29C022 | `W29C020C.pdf` p.4 | 2 × 8 KiB |
| WINBOND W29C040, W29C042 | `Memory_Datasheets/10/W29C040.pdf` p.4 | 2 × 16 KiB |

The two Winbond rows get the fact from the datasheet of one name. No datasheet of the W29C020,
W29C022 or W29C042 was found. The datasheets of AT29C256, AT29C512, W29C010M, W29EE011 and
W29C512A give no boot blocks. The other `0x05` rows have no datasheet here and no fact.

The file accepts only `true`, and only on an algorithm `0x05` row. A row that matches no generated
row stops the generator. `convert_to_programmer` sets `FLAG_BOOT_BLOCK_LOCKOUT` (`0x800`, the bit
of `FLAG_UNLOCK_555`) for a `0x05` row with the field. The firmware then reads the two status bytes
before a chip erase and before a write. A lock refuses the erase (a warning with `--force`), and a
write reads each page back, so a page in a locked block fails with `MSG_ERR_VERIFY`. Firmware that
does not know the flag ignores it on `0x05`.
