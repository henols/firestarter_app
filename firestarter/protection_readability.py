"""Hand-curated family-level protection-readability table.

HAND-CURATED DELIBERATELY. `infoic.xml` was measured and cannot supply
protection readability at all: W29C020C (readable, permanently-locking boot
block) is flag-identical to W29EE011 (SDP-only, unreadable) -- two devices this
table must tell apart carry the same upstream bits -- and the whole AMD
Autoselect-readable group carries no protection bits of its own. With no
machine-derivable axis, a cited transcription of the one document that does
state readability is the honest option.

The source is the wiki page `Lockable PROMs`, whose `## Key` section defines
the Yes-sector / Yes-global / Yes-special / Indirect / No / Permanent
vocabulary this module reads off row by row.

Coverage is algorithms 0x05 and 0x06 only; the remaining rows are
algorithm-derivable and need no curated token.

FAIL-CLOSED: a token in neither the readable nor the not-readable set resolves
to `undocumented` by complement, so forgetting to curate a token can only ever
produce a refusal downstream -- never a silently-granted permission to read
silicon.

Exact string matching cannot build this table: the document writes families in
elided shorthand (`Am29F010 / F010B`), where a bare suffix continues the row's
shared stem rather than naming an independent part. Curating a token means
recognising which row's stem it continues, or that none does.

One recorded ambiguity: the document's row key covers both `W29C020` and
`W29C020C`, but every restatement names `W29C020C` only. The token the
restatements are silent about takes the MORE RESTRICTIVE reading, and the
disagreement is recorded in AMBIGUOUS_DOC_CITATIONS rather than erased.
"""

from __future__ import annotations

from collections.abc import Mapping

# Import purity: this module's top-level imports are limited to the standard
# library (__future__, collections.abc, typing), firestarter.protocols (the
# generated protocol table, itself stdlib-only) and firestarter.sdp_capability.
# The last one is admitted only because it is itself import-pure, keeping the
# tree shallow and checkable, and because exactly one name is needed from it --
# `split_part_number_tokens`, whose
# no-parenthetical-stripping rule is a measured correctness requirement that
# must not be copied a second time.
#
# No click, no json, no pathlib, no firestarter.database, no
# firestarter.sdp_honesty: the composed refusal PROSE lives one layer up in
# lock_status.py, so the caveat sentence keeps its single home.
from typing import Any

# The one import the declared purity invariant admits beyond {__future__,
# collections.abc, typing}: `split_part_number_tokens` is not re-implemented
# here because its no-parenthetical-stripping rule
# (`120-SDP-PARTITION.md` §5) is a measured correctness requirement, and a
# second copy would be exactly the drift this codebase keeps removing.
from firestarter.protocols import EPROM_PROTOCOL_IDS, PROTOCOLS, SRAM_PROTOCOL_IDS
from firestarter.sdp_capability import split_part_number_tokens


def _protocol_ids_of_family(*families: str) -> frozenset[int]:
    return frozenset(
        protocol_id
        for protocol_id, (_, family, _) in PROTOCOLS.items()
        if family in families
    )


# The three readability states, frozen. `undocumented` deliberately has no
# backing collection anywhere in this module — it is the complement of the
# union of the two frozensets below, so a token can reach it only by absence,
# never by an explicit assignment that could itself be wrong. Adding a fourth
# state is forbidden; DESIGN.md §5(a) restates this for the disputed-token
# ambiguity specifically: the tiebreak does not add a state, it only decides
# which of the existing three a disputed token lands in.
READABILITY_STATES: tuple[str, ...] = (
    "documented-readable",
    "documented-not-readable",
    "undocumented",
)

# Reason-fragment constants. Tests assert on these stable substrings rather
# than on whole composed sentences, so a later prose rewording cannot silently
# collapse two distinct reasons into one. The full sentences are composed one
# layer up, in `protection_gate_for_entry` and `lock_status.py`, not here.
REASON_NOT_FOUND = "not found in the chip database"
REASON_NO_MECHANISM = "has no write-protection mechanism at all"
REASON_NOT_IMPLEMENTED = "documented but this codebase does not read it"
REASON_NOT_READABLE = "documented as not having a readable protection state"
REASON_UNDOCUMENTED_ALIAS = "not documented in lockable-proms.md"
REASON_READ_PERMITTED = "every alias documented-readable; silicon read permitted"

# A **gate** token, not one of the eight output classes — the CLI never
# prints this string. `protection_gate_for_entry` returns it
# internally to mean "proceed to the silicon read"; `lock_status.py` (plan
# ) is the only place the eight class tokens are assembled and
# emitted.
GATE_TOKEN_READ_PERMITTED: str = "read_permitted"
# Four of the eight output classes are reachable from THIS module — never
# `protected` and never `unprotected`, both of which require a real silicon
# read and therefore live only in `lock_status.py`, whose
# signature accepts a device response and this module's does not. The
# literals below are the same class tokens; this module
# only ever hands one of these five (including GATE_TOKEN_READ_PERMITTED
# above) back to a caller.
GATE_TOKEN_NO_MECHANISM: str = "no_mechanism"
GATE_TOKEN_NOT_IMPLEMENTED: str = "not_implemented"
GATE_TOKEN_NOT_READABLE: str = "not_readable"
GATE_TOKEN_UNDOCUMENTED_ALIAS: str = "undocumented_alias"

# ---------------------------------------------------------------------------
# Protocol-id classification. Every `protocol-id` value the
# chip database carries lands in exactly one of these four frozensets, or
# `protection_gate_for_entry` raises naming the row — there is no default
# branch. Counts measured directly against the shipped
# `chip_database.json` (`programming.algorithm`, summed per protocol id);
# 405 + 40 + 84 + 217 == 746, the full row count.
NO_MECHANISM_PROTOCOL_IDS: frozenset[int] = EPROM_PROTOCOL_IDS | SRAM_PROTOCOL_IDS
# 405 rows — the seven named no-mechanism algorithms: UV-EPROM 0x07
# (170) / 0x08 (127) / 0x0B (32); SRAM/NVRAM 0x0E (20) / 0x27 (2) / 0x28
# (34) / 0x29 (20). 170+127+32+20+2+34+20 == 405.

NOT_IMPLEMENTED_PROTOCOL_IDS: frozenset[int] = _protocol_ids_of_family(
    "flash_intel", "not_implemented"
)
# 40 rows — the corrected census, superseding
# VALIDATION.md's earlier figure of 39:
#   0x10 (16, 39 rows: Intel/AMD/Catalyst/ST) — documented-readable per
#   `lockable-proms.md`, but this release deliberately does not implement
#   the read.
#   0x34 (52, 1 row: XICOR/X88C64P,X88C64S) — the seven no-mechanism
#   algorithms sum to 405, not 406; this row is the 406th and lands in no
#   class under the prose as written. It carries
#   `support_status: "protocol-not-implemented"` and
#   `protect_off_before: true`, so classing it `no_mechanism` would assert
#   an absence of mechanism upstream directly contradicts — the
#   fabricated claim. `not_implemented` is the
#   honest reading for both members: neither has code in this project that
#   reads its protection state, for two different reasons.

NOT_READABLE_PROTOCOL_IDS: frozenset[int] = _protocol_ids_of_family("eeprom_28c")
# 84 rows — the 0x0D EEPROM_PARALLEL family. No curated
# token table is consulted for this protocol id: every row is documented
# as not having a readable protection state (`sdp_capability.py`'s SDP
# lock/unlock capability is a different question — whether the *command*
# is safe to send — not whether the *state* is readable back).

CURATION_PROTOCOL_IDS: frozenset[int] = _protocol_ids_of_family(
    "flash_5v_page", "flash_nor_unlock"
)
# 217 rows (0x05: 27, 0x06: 190) — the only two protocol ids for which
# `readability_for_token` (and therefore `DOCUMENTED_READABLE_TOKENS` /
# `DOCUMENTED_NOT_READABLE_TOKENS` / `AMBIGUOUS_DOC_CITATIONS`) is
# consulted at all.


def protection_gate_for_entry(
    entry: Mapping[str, Any] | None, display_name: str
) -> tuple[str, str]:
    """Resolve one full entry dict to one gate token.

    Returns `(class_token, reason)`. The token is structurally NEVER
    `protected` or `unprotected` -- neither literal appears anywhere in this
    module in any quoting style. Those require a real silicon read and are
    assembled only in `lock_status.py`, whose signature accepts a device
    response; this one's does not, and that is the mechanism, not a convention.

    Guard cascade, one early return per outcome:

    1. A falsy entry raises KeyError. Deliberately unlike
       `sdp_capability_for_entry`, which returns a refusal for an unknown chip:
       none of the eight classes means "chip unknown", and inventing one would
       be a fabricated value. The CLI raises ChipNotFoundError before this is
       ever called.
    2. A missing `protocol-id` raises KeyError naming the likely caller
       mistake -- never a silent `.get(..., default)`.
    3-5. Membership in the no-mechanism / not-implemented / not-readable
       protocol sets returns the matching token. Never worded to read as
       unprotected.
    6. A curation protocol resolves every alias in `entry["name"]` under a
       UNANIMITY rule -- one entry, one answer, never a per-token verdict. Any
       undocumented token wins, else any documented-not-readable token, else
       read-permitted. The refusal names every offending alias with its state
       and appends any recorded ambiguity note, so a disagreement surfaces in
       the refusal rather than sitting inert.
    7. Anything else raises ValueError naming the id and the display name.
       There is deliberately NO default branch: a new DB row with a novel
       algorithm must fail loudly rather than land in a class it was never
       adjudicated for.

    No branch reads `entry["programming"]`. If a future edit needs those
    advisory fields, use `.get(...)` with a strict `is True` -- two rows carry
    neither key at all.

    Pure: no serial, no Click, no DB construction, no file I/O.
    """
    if not entry:
        raise KeyError(
            f"protection_gate_for_entry: no entry for {display_name.upper()!r}. "
            "The caller must resolve the chip before asking about its "
            "protection state -- a falsy/None entry means the caller did "
            "not. None of the eight output classes means 'chip "
            "unknown', so this function never invents one; the CLI must "
            "resolve the chip via db.get_eprom() and raise "
            "ChipNotFoundError before ever reaching this predicate."
        )

    if "protocol-id" not in entry:
        raise KeyError(
            f"protection_gate_for_entry: entry for {display_name.upper()!r} "
            "has no 'protocol-id' key. This is very likely the "
            "*programmer* dict returned by resolve_chip()/"
            "convert_to_programmer(), which carries neither 'protocol-id' "
            "nor 'name' -- pass the full dict returned by db.get_eprom() "
            "instead. A silent default here is exactly how "
            "check_eprom_blank's SRAM_PROTOCOL_IDS short-circuit became "
            "vacuous in production; this predicate hard-fails instead of "
            "guessing."
        )

    protocol_id = entry["protocol-id"]

    if protocol_id in NO_MECHANISM_PROTOCOL_IDS:
        return GATE_TOKEN_NO_MECHANISM, (
            f"{display_name.upper()}: {REASON_NO_MECHANISM}"
        )

    if protocol_id in NOT_IMPLEMENTED_PROTOCOL_IDS:
        if protocol_id == 0x10:
            detail = (
                "documented readable per lockable-proms.md, but this "
                "release implements no read for protocol 0x10"
            )
        else:
            detail = (
                "no protocol handler exists for this part at all "
                "(support_status: protocol-not-implemented)"
            )
        return GATE_TOKEN_NOT_IMPLEMENTED, (
            f"{display_name.upper()}: {REASON_NOT_IMPLEMENTED} ({detail})"
        )

    if protocol_id in NOT_READABLE_PROTOCOL_IDS:
        return GATE_TOKEN_NOT_READABLE, (
            f"{display_name.upper()}: {REASON_NOT_READABLE}"
        )

    if protocol_id in CURATION_PROTOCOL_IDS:
        tokens = split_part_number_tokens(entry.get("name") or display_name)
        offending = [
            (token, readability_for_token(token))
            for token in tokens
            if readability_for_token(token) != READABILITY_STATES[0]
        ]
        described = []
        for token, state in offending:
            annotation = f"{token} ({state})"
            ambiguity_note = AMBIGUOUS_DOC_CITATIONS.get(token)
            if ambiguity_note:
                annotation = f"{annotation} [{ambiguity_note}]"
            described.append(annotation)

        if any(state == READABILITY_STATES[2] for _token, state in offending):
            return GATE_TOKEN_UNDOCUMENTED_ALIAS, (
                f"{display_name.upper()}: {REASON_UNDOCUMENTED_ALIAS}: "
                f"{'; '.join(described)}"
            )
        if any(state == READABILITY_STATES[1] for _token, state in offending):
            return GATE_TOKEN_NOT_READABLE, (
                f"{display_name.upper()}: {REASON_NOT_READABLE}: {'; '.join(described)}"
            )
        return GATE_TOKEN_READ_PERMITTED, (
            f"{display_name.upper()}: {REASON_READ_PERMITTED}"
        )

    raise ValueError(
        f"protection_gate_for_entry: protocol-id {protocol_id} for "
        f"{display_name.upper()!r} is not classed by this module. Every "
        "protocol id must land in NO_MECHANISM_PROTOCOL_IDS, "
        "NOT_IMPLEMENTED_PROTOCOL_IDS, NOT_READABLE_PROTOCOL_IDS or "
        "CURATION_PROTOCOL_IDS -- a synthetic or newly-added algorithm "
        "must be classed there before this row can be answered. No "
        "default branch exists; a silent fallback would make the "
        "exhaustiveness walk unwritable."
    )


def protection_gate(chip_name: str, db: Any) -> tuple[str, str]:
    """Name-keyed wrapper: `protection_gate_for_entry(db.get_eprom(chip_name), chip_name)`.

    So a caller cannot accidentally reach the predicate with a programmer
    dict from `resolve_chip()`/`convert_to_programmer()` — it always goes
    through `db.get_eprom()` first, mirroring `sdp_capability()`'s wrapper.
    """
    return protection_gate_for_entry(db.get_eprom(chip_name), chip_name)


# ---------------------------------------------------------------------------
# The curated surface: algorithms 0x05 (Winbond/Atmel/SST 5V boot-block) and
# 0x06 (AMD Autoselect and command-compatible clones). Every token below is
# transcribed from a specific `lockable-proms.md` row, cited by line number,
# section and verbatim row-key text so it can be found by substring search.
#
# SUFFIX-COLLAPSING RULE: a row names a family by its shared numeric stem plus
# a few explicit suffixes. Where the DB's aliases for that same stem carry
# additional orientation or revision suffixes the row does not spell out, the
# row's verdict extends to them -- never to a different numeric stem, and NEVER
# across a voltage-class change (5 V "F" vs low-voltage "LV"/"BV" are always
# curated separately).
DOCUMENTED_READABLE_TOKENS: frozenset[str] = frozenset(
    {
        # WINBOND -- lockable-proms.md:21 §1 "W29C020 / W29C020C"
        # Yes-special, boot-block status readable in Product ID mode, permanence Yes.
        # W29C020C matches the row verbatim; see AMBIGUOUS_DOC_CITATIONS for bare W29C020.
        "W29C020C",
        # AMD -- lockable-proms.md:38 §2 "Am29F010 / F010B" [1]
        # Yes-sector (Autoselect Sector Protection Verify), normally reversible.
        "AM29F010",
        "AM29F010B",
        # AMD -- lockable-proms.md:39 §2 "Am29F002 / F002B / F002NB" [1]
        # Yes-sector, boot-sector protection, normally reversible. Boot-orientation
        # suffix variants (BB/BT/T/NBB/NBT/NT) collapsed onto the named base/B/NB stem.
        "AM29F002B",
        "AM29F002BB",
        "AM29F002BT",
        "AM29F002NB",
        "AM29F002NBB",
        "AM29F002NBT",
        "AM29F002NT",
        "AM29F002T",
        # AMD -- lockable-proms.md:41 §2 "Am29F040 / F040B" [1]
        # Yes-sector, normally reversible.
        "AM29F040",
        "AM29F040B",
        # FUJITSU -- lockable-proms.md:67 §3 "MBM29F010 / F020 / F040 / F080"
        # Yes-sector, normally not permanent.
        "MBM29F040",
        # FUJITSU -- lockable-proms.md:68 §3 "MBM29F002 / F200 / F400 / F800"
        # Yes-sector, normally not permanent.
        "MBM29F002B",
        "MBM29F002T",
        # HYNIX / HYUNDAI -- lockable-proms.md:181 §10 "HY29Fxxx"
        # Usually yes-sector, Hynix AMD-compatible families. Explicit document
        # wildcard ("xxx"); §10's table carries no permanence column at all.
        "HY29F002T",
        "HY29F040",
        "HY29F040A",
        "HY29F040T",
        # CFEON / EON -- lockable-proms.md:161 §8 "EN29F010 / F020 / F040 / F080"
        # Yes-sector, normally not permanent.
        "EN29F010",
        "EN29F040",
        "EN29F040A",
        # CFEON / EON -- lockable-proms.md:162 §8 "EN29F002 / F200 / F400 / F800"
        # Yes-sector, normally not permanent. Boot-orientation suffix variants
        # (AB/ANB/ANT/AT/B/NB/NT/T) collapsed onto the named base/200/400/800 stem.
        "EN29F002AB",
        "EN29F002ANB",
        "EN29F002ANT",
        "EN29F002AT",
        "EN29F002B",
        "EN29F002NB",
        "EN29F002NT",
        "EN29F002T",
        # CFEON / EON -- lockable-proms.md:163 §8 "EN29LVxxx"
        # Yes-sector, normally not permanent. Explicit document wildcard.
        "EN29LV040A",
        # MACRONIX(MXIC) -- lockable-proms.md:114 §5 "MX29F010 / F020 / F040" [4]
        # Yes-sector, Sector Protect Verify in Auto Select mode, normally not permanent.
        "MX29F040",
        "MX29F040C",
        # MACRONIX(MXIC) -- lockable-proms.md:115 §5 "MX29F001 / F002" [4]
        # Yes-sector, boot-sector devices, normally not permanent. Suffix variants
        # collapsed onto the named 001/002 stem.
        "MX29F001B",
        "MX29F001T",
        "MX29F002B",
        "MX29F002NB",
        "MX29F002NT",
        "MX29F002T",
        # MACRONIX(MXIC) -- lockable-proms.md:125 §5 "MX29LVxxx" [5]
        # Yes-sector, usually reversible. Explicit document wildcard.
        "MX29LV002CB",
        "MX29LV002CT",
        "MX29LV002NCB",
        "MX29LV002NCT",
        # SGS-THOMSON / ST -- lockable-proms.md:136 §6 "M29F010 / F020 / F040 / F080"
        # Yes-sector, usually reversible.
        "M29F010B",
        "M29F040B",
        # SGS-THOMSON / ST -- lockable-proms.md:137 §6 "M29F002 / F200 / F400 / F800"
        # Yes-sector, usually reversible. Boot-orientation suffix variants
        # (B/BB/BNB/BNT/BT/NT) collapsed onto the named base/200/400/800 stem.
        "M29F002B",
        "M29F002BB",
        "M29F002BNB",
        "M29F002BNT",
        "M29F002BT",
        "M29F002NT",
        "M29F002T",
        # WINBOND -- lockable-proms.md:25 §1 "W49F002 / W49F002U"
        # Yes-sector/special, boot sectors, usually reversible with proper voltage.
        "W49F002",
        "W49F002A",
        "W49F002B",
        "W49F002U",
        # WINBOND -- lockable-proms.md:26 §1 "W49F020"
        # Yes-sector, individual sectors, usually not permanent.
        "W49F020",
        # ATMEL -- lockable-proms.md:283 §16 "AT49BV/LVxxx"
        # Yes-sector/special, sector protection. Explicit document wildcard covering
        # any AT49BV*/AT49LV*-prefixed token; permanence is mixed ("Some lock bits
        # permanent") so recorded as unknown rather than permanent or reversible.
        # Does NOT cover the AT49H-prefixed variants (AT49HBV010, AT49HLV010,
        # AT49HF010) -- the inserted H is not part of this wildcard's literal
        # prefix and no other row names it, so those three tokens are undocumented.
        "AT49BV001",
        "AT49BV001A",
        "AT49BV001AN",
        "AT49BV001ANT",
        "AT49BV001AT",
        "AT49BV001N",
        "AT49BV001NT",
        "AT49BV001T",
        "AT49BV002",
        "AT49BV002A",
        "AT49BV002AN",
        "AT49BV002ANT",
        "AT49BV002AT",
        "AT49BV002N",
        "AT49BV002NT",
        "AT49BV002T",
        "AT49BV010",
        "AT49BV020",
        "AT49BV040",
        "AT49BV040A",
        "AT49BV040B",
        "AT49BV040T",
        "AT49BV512",
        "AT49LV001",
        "AT49LV001N",
        "AT49LV001NT",
        "AT49LV001T",
        "AT49LV002",
        "AT49LV002N",
        "AT49LV002NT",
        "AT49LV002T",
        "AT49LV010",
        "AT49LV020",
        "AT49LV040",
        "AT49LV040T",
        "AT49LV512",
        # ATMEL -- lockable-proms.md:280 §16 "AT49F001 / F002"
        # Yes-special on many variants, boot-block lockout, often permanent. The
        # readability cell bolds the exact section-Key term Yes-special, hedged
        # by on many variants; read here as documented-readable per the literal
        # bolded value. Suffix variants collapsed onto the named 001/002 stem.
        "AT49F001",
        "AT49F001A",
        "AT49F001AN",
        "AT49F001ANT",
        "AT49F001AT",
        "AT49F001N",
        "AT49F001NT",
        "AT49F001T",
        "AT49F002",
        "AT49F002A",
        "AT49F002AN",
        "AT49F002ANT",
        "AT49F002AT",
        "AT49F002N",
        "AT49F002NT",
        "AT49F002T",
    }
)

# The complementary destination: a token whose covering row's readability
# column is `No`, `Indirect`, variant-dependent, or otherwise declines a clean
# readable verdict per §Key. Per `lockable-proms.md:3`, indirect (write→verify)
# methods are explicitly excluded from "readable" -- an `Indirect` row is not
# readable.
DOCUMENTED_NOT_READABLE_TOKENS: frozenset[str] = frozenset(
    {
        # WINBOND -- lockable-proms.md:20 §1 "W29C010 / W29C010M"
        # Usually no for SDP -- a command-sequence requirement, not a readable lock bit.
        "W29C010",
        # WINBOND -- lockable-proms.md:21 §1 "W29C020 / W29C020C"
        # Tiebreak: the row covers both parts but every
        # restatement (lines 30, 335, 350) names W29C020C only. Bare W29C020 takes
        # the more-restrictive state by rule. See AMBIGUOUS_DOC_CITATIONS.
        "W29C020",
        # WINBOND -- lockable-proms.md:22 §1 "W29C040 / W29C040P"
        # Variant-dependent: the readable part is W29C020C, not this family.
        "W29C040",
        # WINBOND -- lockable-proms.md:23 §1 "W29EE011 / W29EE012"
        # Usually no for SDP, whole device.
        "W29EE011",
        "W29EE012",
        # ATMEL -- lockable-proms.md:266 §15 "AT29C256"
        # No explicit SDP state.
        "AT29C256",
        # ATMEL -- lockable-proms.md:267 §15 "AT29C512"
        # No explicit SDP state.
        "AT29C512",
        # ATMEL -- lockable-proms.md:268 §15 "AT29C010 / 010A" [7]
        # No explicit SDP state.
        "AT29C010A",
        # ATMEL -- lockable-proms.md:269 §15 "AT29C020 / 020A" [7]
        # No explicit SDP state.
        "AT29C020",
        # ATMEL -- lockable-proms.md:270 §15 "AT29C040 / 040A" [7]
        # No explicit SDP state.
        "AT29C040",
        "AT29C040A",
        # ATMEL -- lockable-proms.md:271 §15 "AT29LV010 / LV020 / LV040"
        # Usually no. LV020/LV040 match the row's bare stems verbatim; the DB's
        # A-suffixed siblings (AT29LV010A, AT29LV040A) are NOT covered -- this
        # row names no A continuation, unlike the AT29C010/010A and AT29C040/040A
        # rows above, which do -- so those two tokens are undocumented instead.
        "AT29LV020",
        "AT29LV040",
        # ATMEL -- lockable-proms.md:279 §16 "AT49F010 / F020 / F040"
        # Variant-dependent, boot-block lockout or sector lock.
        "AT49F010",
        "AT49F020",
        "AT49F040",
        # ATMEL -- lockable-proms.md:281 §16 "AT49F040A"
        # Check exact revision -- variant-dependent. AT49F040T's T suffix
        # collapses onto this row's 040A stem the same way AT49F040 (bare, from
        # the row above) does.
        "AT49F040A",
        "AT49F040T",
        # CHINGIS / PMC -- lockable-proms.md:180 §10 "PM29F002 / F004 and similar"
        # Variant-dependent, datasheet required. Does NOT extend to PM39F010/020/040
        # -- 39 is a different digit family from 29, not a suffix continuation.
        "PM29F002B",
        "PM29F002T",
        "PM29F004B",
        "PM29F004T",
        # SST -- lockable-proms.md:243 §14 "SST39SF010A / SF020A / SF040" [6]
        # No explicit lock bit -- hardware/software data protection, not a
        # conventional individually-lockable sector with a status query.
        "SST39SF010",
        "SST39SF010A",
        "SST39SF020",
        "SST39SF020A",
        "SST39SF040",
        # SST -- lockable-proms.md:244 §14 "SST39VF010 / VF020 / VF040"
        # Usually no explicit lock bit.
        "SST39VF010",
        "SST39VF020",
        "SST39VF040",
        "SST39VF040A",
        # SST -- lockable-proms.md:254 §14 "SST39SF512 / 010 / 020 older revisions"
        # Usually no for SDP.
        "SST39SF512",
        "SST39SF512A",
        # WINBOND -- lockable-proms.md:28 §1 "W39L010 / W39L020 / W39L040"
        # Variant-dependent, boot blocks or sectors, 3.3V families.
        "W39L040A",
    }
)

# A disagreement in the source document, recorded rather than resolved. The
# tiebreak rule in words: where the source document's table row and its own
# restatements disagree about whether a token is covered, the token takes the
# **more restrictive** readability state -- it is not adjudicated per entry by
# curator judgement -- a rejected alternative, and forbidden.
# Consequence, stated so it cannot be missed: the worked
# `W29C020,W29C020C,W29C022` DB entry refuses regardless of how this
# tiebreak resolves, because `W29C022` is undocumented either way -- the
# tiebreak changes only how many offending aliases the refusal names (one vs.
# two), never the entry's verdict. Recorded alongside: all three aliases
# -- W29C020, W29C020C, W29C022 -- are one upstream `<ic>` entry with one chip
# id `0x0000da45`, so no firmware read could distinguish which of the three
# parts is actually in the socket, whatever this tiebreak resolves to.
AMBIGUOUS_DOC_CITATIONS: Mapping[str, str] = {
    "W29C020": (
        "lockable-proms.md:21 names the row key 'W29C020 / W29C020C' (Yes-special, "
        "covering both parts), but every restatement elsewhere in the document -- "
        "lockable-proms.md:30, :335, and :350 -- names 'W29C020C' only, never bare "
        "W29C020. Bare W29C020 appears exactly once in the document's 399 lines: "
        "the :21 row key itself. Tiebreak rule (DESIGN.md §5): the more-restrictive "
        "reading wins, so W29C020 curates to documented-not-readable."
    ),
}


def readability_for_token(token: str) -> str:
    """Resolve one alias token to a `READABILITY_STATES` member.

    Fail-closed by construction: a token is `documented-readable` only if it is
    a literal member of `DOCUMENTED_READABLE_TOKENS`; `documented-not-readable`
    only if a literal member of `DOCUMENTED_NOT_READABLE_TOKENS`; every other
    token -- including one this module's author simply forgot to curate -- is
    `undocumented` by complement. The two membership tests are `in` checks
    against the frozenset names themselves (never a subscript or dict lookup),
    because `151-09`'s AST gate detects permit-by-default by looking for
    exactly that compare shape.
    """
    if token in DOCUMENTED_READABLE_TOKENS:
        return READABILITY_STATES[0]
    if token in DOCUMENTED_NOT_READABLE_TOKENS:
        return READABILITY_STATES[1]
    return READABILITY_STATES[2]


# ---------------------------------------------------------------------------
# Mechanism and permanence: two independent reporting-only axes transcribed
# from `lockable-proms.md` §Key alongside readability. `lockable-proms.md`
# treats readability and permanence as independent axes (a part can be
# documented-not-readable and still have a documented, even permanent,
# protection mechanism -- W29C020C is the case where permanence matters most,
# and it is documented-readable *and* permanent).
#
# These two axes are **reporting-only**. They do not gate answering anywhere:
# the read/refuse decision keys only on the readability axis above, never
# on mechanism or permanence. Consequently the AST gate's rule for these
# two mappings is deliberately **weaker** than the literal-frozenset-membership
# rule it applies to readability -- stated here in words so the weakening is
# not left implicit, and restated in that gate's own docstring.
MECHANISM_STATES: tuple[str, ...] = (
    "boot_block_lockout",
    "sector_protection",
    "boot_block_or_sector_variant",
    "whole_device_sdp",
    "sdp_no_readable_lock_bit",
    "unknown",
)

PERMANENCE_STATES: tuple[str, ...] = (
    "permanent",
    "reversible",
    "unknown",
)

# Keys are drawn only from the union of the two curated frozensets above --
# never from the undocumented complement, which by definition has no
# documented mechanism. Grouped by mechanism value; every token in a group
# shares the citation already given for it above in DOCUMENTED_READABLE_TOKENS
# / DOCUMENTED_NOT_READABLE_TOKENS.
MECHANISM_BY_TOKEN: Mapping[str, str] = {
    # -> "whole_device_sdp": W29C010 (:20), AT29C* family (:266-271), W29EE011/012 (:23)
    "AT29C010A": "whole_device_sdp",
    "AT29C020": "whole_device_sdp",
    "AT29C040": "whole_device_sdp",
    "AT29C040A": "whole_device_sdp",
    "AT29C256": "whole_device_sdp",
    "AT29C512": "whole_device_sdp",
    "AT29LV020": "whole_device_sdp",
    "AT29LV040": "whole_device_sdp",
    "W29C010": "whole_device_sdp",
    "W29EE011": "whole_device_sdp",
    "W29EE012": "whole_device_sdp",
    # -> "boot_block_lockout": W29C020/W29C020C (:21), AT49F001/F002 (:280)
    "AT49F001": "boot_block_lockout",
    "AT49F001A": "boot_block_lockout",
    "AT49F001AN": "boot_block_lockout",
    "AT49F001ANT": "boot_block_lockout",
    "AT49F001AT": "boot_block_lockout",
    "AT49F001N": "boot_block_lockout",
    "AT49F001NT": "boot_block_lockout",
    "AT49F001T": "boot_block_lockout",
    "AT49F002": "boot_block_lockout",
    "AT49F002A": "boot_block_lockout",
    "AT49F002AN": "boot_block_lockout",
    "AT49F002ANT": "boot_block_lockout",
    "AT49F002AT": "boot_block_lockout",
    "AT49F002N": "boot_block_lockout",
    "AT49F002NT": "boot_block_lockout",
    "AT49F002T": "boot_block_lockout",
    "W29C020": "boot_block_lockout",
    "W29C020C": "boot_block_lockout",
    # -> "boot_block_or_sector_variant": AT49F010/020/040 (:279), AT49F040A (:281),
    #    W29C040 (:22), W39L040A (:28)
    "AT49F010": "boot_block_or_sector_variant",
    "AT49F020": "boot_block_or_sector_variant",
    "AT49F040": "boot_block_or_sector_variant",
    "AT49F040A": "boot_block_or_sector_variant",
    "AT49F040T": "boot_block_or_sector_variant",
    "W29C040": "boot_block_or_sector_variant",
    "W39L040A": "boot_block_or_sector_variant",
    # -> "sdp_no_readable_lock_bit": SST39SF*/SST39VF* (:243, :244, :254)
    "SST39SF010": "sdp_no_readable_lock_bit",
    "SST39SF010A": "sdp_no_readable_lock_bit",
    "SST39SF020": "sdp_no_readable_lock_bit",
    "SST39SF020A": "sdp_no_readable_lock_bit",
    "SST39SF040": "sdp_no_readable_lock_bit",
    "SST39SF512": "sdp_no_readable_lock_bit",
    "SST39SF512A": "sdp_no_readable_lock_bit",
    "SST39VF010": "sdp_no_readable_lock_bit",
    "SST39VF020": "sdp_no_readable_lock_bit",
    "SST39VF040": "sdp_no_readable_lock_bit",
    "SST39VF040A": "sdp_no_readable_lock_bit",
    # -> "unknown": PM29F002/F004 (:180, no mechanism detail given at all)
    "PM29F002B": "unknown",
    "PM29F002T": "unknown",
    "PM29F004B": "unknown",
    "PM29F004T": "unknown",
    # -> "sector_protection": every Yes-sector / Yes-sector-special AMD-Autoselect-
    #    compatible family cited in DOCUMENTED_READABLE_TOKENS above (AMD, Fujitsu,
    #    Hynix/Hyundai, EON/CFEON, Macronix, ST/SGS-Thomson, Winbond W49F, AT49BV/LVxxx)
    "AM29F002B": "sector_protection",
    "AM29F002BB": "sector_protection",
    "AM29F002BT": "sector_protection",
    "AM29F002NB": "sector_protection",
    "AM29F002NBB": "sector_protection",
    "AM29F002NBT": "sector_protection",
    "AM29F002NT": "sector_protection",
    "AM29F002T": "sector_protection",
    "AM29F010": "sector_protection",
    "AM29F010B": "sector_protection",
    "AM29F040": "sector_protection",
    "AM29F040B": "sector_protection",
    "AT49BV001": "sector_protection",
    "AT49BV001A": "sector_protection",
    "AT49BV001AN": "sector_protection",
    "AT49BV001ANT": "sector_protection",
    "AT49BV001AT": "sector_protection",
    "AT49BV001N": "sector_protection",
    "AT49BV001NT": "sector_protection",
    "AT49BV001T": "sector_protection",
    "AT49BV002": "sector_protection",
    "AT49BV002A": "sector_protection",
    "AT49BV002AN": "sector_protection",
    "AT49BV002ANT": "sector_protection",
    "AT49BV002AT": "sector_protection",
    "AT49BV002N": "sector_protection",
    "AT49BV002NT": "sector_protection",
    "AT49BV002T": "sector_protection",
    "AT49BV010": "sector_protection",
    "AT49BV020": "sector_protection",
    "AT49BV040": "sector_protection",
    "AT49BV040A": "sector_protection",
    "AT49BV040B": "sector_protection",
    "AT49BV040T": "sector_protection",
    "AT49BV512": "sector_protection",
    "AT49LV001": "sector_protection",
    "AT49LV001N": "sector_protection",
    "AT49LV001NT": "sector_protection",
    "AT49LV001T": "sector_protection",
    "AT49LV002": "sector_protection",
    "AT49LV002N": "sector_protection",
    "AT49LV002NT": "sector_protection",
    "AT49LV002T": "sector_protection",
    "AT49LV010": "sector_protection",
    "AT49LV020": "sector_protection",
    "AT49LV040": "sector_protection",
    "AT49LV040T": "sector_protection",
    "AT49LV512": "sector_protection",
    "EN29F002AB": "sector_protection",
    "EN29F002ANB": "sector_protection",
    "EN29F002ANT": "sector_protection",
    "EN29F002AT": "sector_protection",
    "EN29F002B": "sector_protection",
    "EN29F002NB": "sector_protection",
    "EN29F002NT": "sector_protection",
    "EN29F002T": "sector_protection",
    "EN29F010": "sector_protection",
    "EN29F040": "sector_protection",
    "EN29F040A": "sector_protection",
    "EN29LV040A": "sector_protection",
    "HY29F002T": "sector_protection",
    "HY29F040": "sector_protection",
    "HY29F040A": "sector_protection",
    "HY29F040T": "sector_protection",
    "M29F002B": "sector_protection",
    "M29F002BB": "sector_protection",
    "M29F002BNB": "sector_protection",
    "M29F002BNT": "sector_protection",
    "M29F002BT": "sector_protection",
    "M29F002NT": "sector_protection",
    "M29F002T": "sector_protection",
    "M29F010B": "sector_protection",
    "M29F040B": "sector_protection",
    "MBM29F002B": "sector_protection",
    "MBM29F002T": "sector_protection",
    "MBM29F040": "sector_protection",
    "MX29F001B": "sector_protection",
    "MX29F001T": "sector_protection",
    "MX29F002B": "sector_protection",
    "MX29F002NB": "sector_protection",
    "MX29F002NT": "sector_protection",
    "MX29F002T": "sector_protection",
    "MX29F040": "sector_protection",
    "MX29F040C": "sector_protection",
    "MX29LV002CB": "sector_protection",
    "MX29LV002CT": "sector_protection",
    "MX29LV002NCB": "sector_protection",
    "MX29LV002NCT": "sector_protection",
    "W49F002": "sector_protection",
    "W49F002A": "sector_protection",
    "W49F002B": "sector_protection",
    "W49F002U": "sector_protection",
    "W49F020": "sector_protection",
}

# Keys are drawn only from the same union as MECHANISM_BY_TOKEN. Grouped by
# permanence value; "unknown" covers both explicit "Variant-dependent"/"Device-
# dependent" cells and rows with no permanence column at all (§10's AS29/PM29/
# HY29 table).
PERMANENCE_BY_TOKEN: Mapping[str, str] = {
    # -> "reversible"
    "AM29F002B": "reversible",
    "AM29F002BB": "reversible",
    "AM29F002BT": "reversible",
    "AM29F002NB": "reversible",
    "AM29F002NBB": "reversible",
    "AM29F002NBT": "reversible",
    "AM29F002NT": "reversible",
    "AM29F002T": "reversible",
    "AM29F010": "reversible",
    "AM29F010B": "reversible",
    "AM29F040": "reversible",
    "AM29F040B": "reversible",
    "AT29C010A": "reversible",
    "AT29C020": "reversible",
    "AT29C040": "reversible",
    "AT29C040A": "reversible",
    "AT29C256": "reversible",
    "AT29C512": "reversible",
    "AT29LV020": "reversible",
    "AT29LV040": "reversible",
    "EN29F002AB": "reversible",
    "EN29F002ANB": "reversible",
    "EN29F002ANT": "reversible",
    "EN29F002AT": "reversible",
    "EN29F002B": "reversible",
    "EN29F002NB": "reversible",
    "EN29F002NT": "reversible",
    "EN29F002T": "reversible",
    "EN29F010": "reversible",
    "EN29F040": "reversible",
    "EN29F040A": "reversible",
    "EN29LV040A": "reversible",
    "M29F002B": "reversible",
    "M29F002BB": "reversible",
    "M29F002BNB": "reversible",
    "M29F002BNT": "reversible",
    "M29F002BT": "reversible",
    "M29F002NT": "reversible",
    "M29F002T": "reversible",
    "M29F010B": "reversible",
    "M29F040B": "reversible",
    "MBM29F002B": "reversible",
    "MBM29F002T": "reversible",
    "MBM29F040": "reversible",
    "MX29F001B": "reversible",
    "MX29F001T": "reversible",
    "MX29F002B": "reversible",
    "MX29F002NB": "reversible",
    "MX29F002NT": "reversible",
    "MX29F002T": "reversible",
    "MX29F040": "reversible",
    "MX29F040C": "reversible",
    "MX29LV002CB": "reversible",
    "MX29LV002CT": "reversible",
    "MX29LV002NCB": "reversible",
    "MX29LV002NCT": "reversible",
    "SST39SF010": "reversible",
    "SST39SF010A": "reversible",
    "SST39SF020": "reversible",
    "SST39SF020A": "reversible",
    "SST39SF040": "reversible",
    "SST39SF512": "reversible",
    "SST39SF512A": "reversible",
    "SST39VF010": "reversible",
    "SST39VF020": "reversible",
    "SST39VF040": "reversible",
    "SST39VF040A": "reversible",
    "W29C010": "reversible",
    "W29EE011": "reversible",
    "W29EE012": "reversible",
    "W49F002": "reversible",
    "W49F002A": "reversible",
    "W49F002B": "reversible",
    "W49F002U": "reversible",
    "W49F020": "reversible",
    # -> "permanent"
    "AT49F001": "permanent",
    "AT49F001A": "permanent",
    "AT49F001AN": "permanent",
    "AT49F001ANT": "permanent",
    "AT49F001AT": "permanent",
    "AT49F001N": "permanent",
    "AT49F001NT": "permanent",
    "AT49F001T": "permanent",
    "AT49F002": "permanent",
    "AT49F002A": "permanent",
    "AT49F002AN": "permanent",
    "AT49F002ANT": "permanent",
    "AT49F002AT": "permanent",
    "AT49F002N": "permanent",
    "AT49F002NT": "permanent",
    "AT49F002T": "permanent",
    "W29C020": "permanent",
    "W29C020C": "permanent",
    # -> "unknown"
    "AT49BV001": "unknown",
    "AT49BV001A": "unknown",
    "AT49BV001AN": "unknown",
    "AT49BV001ANT": "unknown",
    "AT49BV001AT": "unknown",
    "AT49BV001N": "unknown",
    "AT49BV001NT": "unknown",
    "AT49BV001T": "unknown",
    "AT49BV002": "unknown",
    "AT49BV002A": "unknown",
    "AT49BV002AN": "unknown",
    "AT49BV002ANT": "unknown",
    "AT49BV002AT": "unknown",
    "AT49BV002N": "unknown",
    "AT49BV002NT": "unknown",
    "AT49BV002T": "unknown",
    "AT49BV010": "unknown",
    "AT49BV020": "unknown",
    "AT49BV040": "unknown",
    "AT49BV040A": "unknown",
    "AT49BV040B": "unknown",
    "AT49BV040T": "unknown",
    "AT49BV512": "unknown",
    "AT49F010": "unknown",
    "AT49F020": "unknown",
    "AT49F040": "unknown",
    "AT49F040A": "unknown",
    "AT49F040T": "unknown",
    "AT49LV001": "unknown",
    "AT49LV001N": "unknown",
    "AT49LV001NT": "unknown",
    "AT49LV001T": "unknown",
    "AT49LV002": "unknown",
    "AT49LV002N": "unknown",
    "AT49LV002NT": "unknown",
    "AT49LV002T": "unknown",
    "AT49LV010": "unknown",
    "AT49LV020": "unknown",
    "AT49LV040": "unknown",
    "AT49LV040T": "unknown",
    "AT49LV512": "unknown",
    "HY29F002T": "unknown",
    "HY29F040": "unknown",
    "HY29F040A": "unknown",
    "HY29F040T": "unknown",
    "PM29F002B": "unknown",
    "PM29F002T": "unknown",
    "PM29F004B": "unknown",
    "PM29F004T": "unknown",
    "W29C040": "unknown",
    "W39L040A": "unknown",
}
