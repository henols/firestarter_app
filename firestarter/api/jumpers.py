"""The shield jumper settings for a chip, as data that a caller can draw.

No shield can sense its jumpers, so the settings come from the revision that the programmer
reports and from the chip's pin map (`firestarter.jumper_table`, the same table that
`firestarter info` shows). Nothing here opens a port.
"""

from __future__ import annotations

from dataclasses import dataclass

from firestarter import jumper_table
from firestarter.codec import revision_name
from firestarter.constants import (
    REVISION_0,
    REVISION_1,
    REVISION_2_0,
    REVISION_2_1,
    REVISION_2_2,
    REVISION_2_3,
)
from firestarter.database import EpromDatabase
from firestarter.exceptions import ChipNotFoundError
from firestarter.jumper_table import Header, HeaderPin, HeaderShape

__all__ = [
    "Header",
    "HeaderPin",
    "HeaderShape",
    "JumperSettings",
    "jumper_settings",
    "revision_family",
]

# Rev 2.0-class is the band that the board measures for Rev 2.0, 2.1 and 2.2. An override names
# the exact revision; without one, the measured band decides, and it gets the two-pin JP4.
_FAMILY_BY_REVISION = {
    REVISION_0: jumper_table.REV01_KEY,
    REVISION_1: jumper_table.REV01_KEY,
    REVISION_2_0: jumper_table.REV20_KEY,
    REVISION_2_1: jumper_table.REV20_KEY,
    REVISION_2_2: jumper_table.REV22_KEY,
    REVISION_2_3: jumper_table.REV22_KEY,
}
_FAMILY_BY_NAME = {
    revision_name(rev): family for rev, family in _FAMILY_BY_REVISION.items()
}


@dataclass(frozen=True)
class JumperSettings:
    """The jumper headers of one shield revision family, set for one chip.

    `family` is the revision family (`"0 & 1"`, `"2.0 & 2.1"` or `"2.2 and later"`). `headers` are
    in board order. `notes` are operator texts that apply to the chip on this family, for example
    "Cut JP5.". `chip` is the chip name, or None: then no header has a jumper.
    """

    family: str
    headers: tuple[Header, ...]
    notes: tuple[str, ...] = ()
    chip: str | None = None


def revision_family(revision: str | None) -> str | None:
    """Return the jumper family of a revision name (`ProgrammerInfo.revision`), or None.

    `Rev 0` and `Rev 1` give `"0 & 1"`; `Rev 2.0-class` and `Rev 2.1` give `"2.0 & 2.1"`;
    `Rev 2.2` and `Rev 2.3` give `"2.2 and later"`. An unknown revision gives None.
    """
    if not revision:
        return None
    return _FAMILY_BY_NAME.get(revision.replace(" (override)", "").strip())


def jumper_settings(
    revision: str | None, chip: str | None = None, *, db: EpromDatabase | None = None
) -> JumperSettings | None:
    """Return the jumper settings of `chip` on a shield of `revision`.

    Returns None when the revision has no known family. With no chip, the headers have no
    jumper. A chip whose pin map has no table entry also gets no jumper, and a note that says
    so: a guessed setting could connect VPP to a live pin.

    Raises `ChipNotFoundError` when `chip` is not in the database.
    """
    family = revision_family(revision)
    if family is None:
        return None
    if chip is None:
        return JumperSettings(family, jumper_table.headers(family, None))
    record = (db or EpromDatabase()).get_eprom(chip)
    if not record:
        raise ChipNotFoundError(chip)
    pin_map = record.get("pin-map")
    entry = jumper_table.lookup(pin_map)
    if entry is None:
        note = jumper_table.NO_ENTRY_FORMAT.format(pin_map=pin_map or "(none)")
        return JumperSettings(family, jumper_table.headers(family, None), (note,), chip)
    notes = tuple(
        jumper_table.NOTE_TEXT[n] for n in jumper_table.notes_for(entry)[family]
    )
    return JumperSettings(family, jumper_table.headers(family, entry), notes, chip)
