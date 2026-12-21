"""`firestarter.api.jumper_settings`: the jumper headers as data a UI can draw."""

from __future__ import annotations

import pytest

from firestarter import jumper_table
from firestarter.api import (
    ChipNotFoundError,
    HeaderShape,
    jumper_settings,
    revision_family,
)
from firestarter.database import EpromDatabase
from firestarter.jumper_table import (
    REV01_KEY,
    REV20_KEY,
    REV22_KEY,
)


@pytest.fixture(scope="module")
def db() -> EpromDatabase:
    return EpromDatabase()


@pytest.mark.parametrize(
    ("revision", "family"),
    [
        ("Rev 0", REV01_KEY),
        ("Rev 1", REV01_KEY),
        ("Rev 2.0-class", REV20_KEY),
        ("Rev 2.1", REV20_KEY),
        ("Rev 2.1 (override)", REV20_KEY),
        ("Rev 2.2", REV22_KEY),
        ("Rev 2.3", REV22_KEY),
        ("rev_unknown", None),
        ("Rev 9", None),
        ("", None),
        (None, None),
    ],
)
def test_the_revision_names_the_family(
    revision: str | None, family: str | None
) -> None:
    assert revision_family(revision) == family


def test_an_unknown_revision_has_no_settings() -> None:
    assert jumper_settings("rev_unknown", "27C256") is None
    assert jumper_settings(None) is None


@pytest.mark.parametrize(
    ("revision", "shapes"),
    [
        ("Rev 1", [HeaderShape.COLUMN] * 3),
        ("Rev 2.0-class", [HeaderShape.PAIR]),
        ("Rev 2.3", [HeaderShape.CORNER]),
    ],
)
def test_no_chip_gives_the_empty_pins(revision: str, shapes: list[str]) -> None:
    settings = jumper_settings(revision)
    assert settings is not None
    assert settings.chip is None
    assert settings.notes == ()
    assert [h.shape for h in settings.headers] == shapes
    assert all(h.bridge is None and h.instruction == "" for h in settings.headers)


def test_rev01_headers_are_in_board_order(db: EpromDatabase) -> None:
    settings = jumper_settings("Rev 0", "AM27C020", db=db)
    assert settings is not None
    jp2, jp1, jp3 = settings.headers
    assert [h.name for h in settings.headers] == ["JP2", "JP1", "JP3"]
    assert [p.label for p in jp2.pins] == ["5V", "A", "A17"]
    assert jp2.pins[0].square and not jp3.pins[0].square
    assert (jp2.common, jp2.bridge) == ("A", "A17")
    assert (jp1.common, jp1.bridge) == ("B", "A13")
    assert (jp3.common, jp3.bridge) == ("VPP", "D")
    assert jp3.instruction == "Bridge VPP to D."


def test_27c256_on_each_family(db: EpromDatabase) -> None:
    rev01 = jumper_settings("Rev 1", "27C256", db=db)
    rev20 = jumper_settings("Rev 2.1", "27C256", db=db)
    rev22 = jumper_settings("Rev 2.2", "27C256", db=db)
    assert rev01 is not None and rev20 is not None and rev22 is not None
    assert rev01.headers[2].bridge == "C"
    (jp4,) = rev20.headers
    assert jp4.bridge == jp4.pins[0].name and jp4.common == jp4.pins[1].name
    assert jp4.instruction == "Fit the jumper (Closed)."
    (jp4,) = rev22.headers
    assert jp4.common == jp4.pins[0].name and jp4.pins[0].square
    assert jp4.bridge == jp4.pins[1].name
    assert jp4.pins[1].label == "toward the board edge"
    assert jp4.instruction == "Fit the jumper toward the board edge."
    assert rev22.chip == "27C256"


def test_a_chip_with_no_jumper_shows_no_bridge(db: EpromDatabase) -> None:
    settings = jumper_settings("Rev 2.3", "W27C512", db=db)
    assert settings is not None
    (jp4,) = settings.headers
    assert jp4.bridge is None
    assert jp4.instruction == "No jumper."


def test_the_notes_of_the_family_are_given(db: EpromDatabase) -> None:
    # The 2716 has VPP on socket pin 25: only Rev 2.2 and later reach it.
    rev01 = jumper_settings("Rev 1", "AM2716", db=db)
    rev22 = jumper_settings("Rev 2.3", "AM2716", db=db)
    assert rev01 is not None and rev22 is not None
    assert jumper_table.VPP_UNREACHABLE_TEXT in rev01.notes
    assert jumper_table.VPP_UNREACHABLE_TEXT not in rev22.notes
    assert rev22.headers[0].bridge == "ZIF socket"


def test_a_pin_map_with_no_entry_gets_empty_pins_and_a_note(
    db: EpromDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jumper_table, "lookup", lambda _key: None)
    settings = jumper_settings("Rev 2.3", "27C256", db=db)
    assert settings is not None
    assert settings.headers[0].bridge is None
    assert settings.notes == (
        jumper_table.NO_ENTRY_FORMAT.format(pin_map=db.get_eprom("27C256")["pin-map"]),
    )


def test_an_unknown_chip_raises(db: EpromDatabase) -> None:
    with pytest.raises(ChipNotFoundError):
        jumper_settings("Rev 2.3", "NO-SUCH-CHIP", db=db)


@pytest.mark.parametrize("pin_map", sorted(jumper_table.JUMPER_TABLE))
def test_the_headers_agree_with_the_info_text(pin_map: str) -> None:
    entry = jumper_table.JUMPER_TABLE[pin_map]
    blocks = jumper_table.render_blocks(entry)
    for family, block in blocks.items():
        headers = jumper_table.headers(family, entry)
        by_name = {h.name.lower(): h.instruction for h in headers}
        assert by_name == {k: j["instruction"] for k, j in block["jumpers"].items()}


def test_an_unknown_family_raises() -> None:
    with pytest.raises(ValueError):
        jumper_table.headers("3.0", None)
