"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Check the structure of the Markdown transcriptions of the scanned datasheets in
datasheets/Memory_Datasheets/. Each transcription is beside its PDF, names the
PDF in its first line, and has one "## PDF page N" section for each page that
its "Pages in this file:" line gives. Each page number is in the page range
that Index.csv gives for the PDF.
"""

import csv
import re
from pathlib import Path

import pytest

_SHEETS = Path(__file__).resolve().parent.parent / "datasheets" / "Memory_Datasheets"
_INDEX = _SHEETS / "Index.csv"
_TRANSCRIPTIONS = sorted(_SHEETS.glob("*/*.md"))

_TITLE = re.compile(
    r"^# .+ — transcription of `Memory_Datasheets/(?P<path>[^`]+\.pdf)`$"
)
_PAGE_LIST = re.compile(r"^Pages in this file: (?P<pages>\d+(?:, \d+)*)$", re.MULTILINE)
_PAGE_HEADING = re.compile(r"^## PDF page (\d+)$", re.MULTILINE)


def _page_counts() -> dict[str, int]:
    with _INDEX.open(newline="", encoding="utf-8") as f:
        return {
            row["Document"]: int(row["PDF pages"])
            for row in csv.DictReader(f)
            if row["PDF pages"]
        }


def _rel(md: Path) -> str:
    return md.relative_to(_SHEETS).as_posix()


def test_transcriptions_exist():
    assert _TRANSCRIPTIONS, f"no transcription found in {_SHEETS}"


@pytest.mark.parametrize("md", _TRANSCRIPTIONS, ids=_rel)
def test_transcription_structure(md: Path):
    text = md.read_text(encoding="utf-8")
    pdf = md.with_suffix(".pdf")
    document = _rel(pdf)

    assert pdf.is_file(), f"{_rel(md)}: no PDF {document} beside it"

    counts = _page_counts()
    assert document in counts, f"{_rel(md)}: Index.csv has no row for {document}"

    title = _TITLE.match(text.splitlines()[0])
    assert title, (
        f"{_rel(md)}: first line is not '# <parts> — transcription of `Memory_Datasheets/<path>.pdf`'"
    )
    assert title["path"] == document, (
        f"{_rel(md)}: first line names {title['path']}, not {document}"
    )

    listed = _PAGE_LIST.search(text)
    assert listed, f"{_rel(md)}: no 'Pages in this file: <n>, ...' line"
    pages = [int(p) for p in listed["pages"].split(", ")]

    headings = [int(p) for p in _PAGE_HEADING.findall(text)]
    assert headings, f"{_rel(md)}: no '## PDF page N' section"
    assert headings == sorted(set(headings)), (
        f"{_rel(md)}: page sections not in ascending order or not unique: {headings}"
    )
    assert headings == pages, (
        f"{_rel(md)}: sections {headings} differ from 'Pages in this file' {pages}"
    )
    assert all(1 <= p <= counts[document] for p in headings), (
        f"{_rel(md)}: a page section is outside 1..{counts[document]} (Index.csv): {headings}"
    )
