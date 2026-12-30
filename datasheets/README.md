# Datasheets

This folder holds the datasheets that the chip database decodes and that the firmware datasheet
tests cite (`firestarter_fw/test/native/avr/DATASHEET_TESTS.md`). Git keeps these files out of the
published package (`MANIFEST.in` prunes `datasheets`).

## Layouts

The folder has two layouts.

- **Flat files.** One PDF for each part, for example `M27C512.pdf`. The firmware tests cite these
  files by name only, for example `M27C512.pdf p.7`.
- **`Memory_Datasheets/`.** Numbered folders `01` to `47`. One folder holds the documents for one
  row of the original source table. A firmware test cites a file in this folder by its path below
  `datasheets/`, for example `Memory_Datasheets/27/TMS2516.pdf p.3`.

`TMS2516.PDF` and `TMS2532.PDF` are a second scan of the TMS2516 and TMS2532 datasheets. The
folders `TMS2516/` and `TMS2532/` hold a Markdown transcription of each scan, with the figures as
PNG files in `images/`.

## Files in `Memory_Datasheets/`

- `Index.csv` has one line for each document: the table row, the path, the number of PDF pages
  and the source URL.
- `Missing.txt` lists the documents that were not found, and the variants that replace them.
  Folder `11` and the rows 41 to 43 have no files.
- `07/` holds the RURP shield schematics (Rev 2, Rev 2.1 and Rev 2.3) as KiCad sources and PDFs.
  `Missing.txt` gives the status of each revision.

## Transcriptions of scanned datasheets

Some PDFs in `Memory_Datasheets/` are scans with no text layer. A text search cannot find a cited
value in them. For each scanned PDF that a firmware test or a meta-repository pin map cites, a
Markdown file with the same stem is beside the PDF, for example `29/AM2716B-AM2732B.md` beside
`29/AM2716B-AM2732B.pdf`.

- The first line is ``# <parts> — transcription of `Memory_Datasheets/<path>.pdf` ``.
- The line `Pages in this file: <n>, <n>, ...` gives the PDF pages that the file transcribes.
- Each transcribed page has one section `## PDF page <n>`. The number is the PDF page, the same
  number that a citation uses, not the page number that is printed on the sheet.
- A citation `Memory_Datasheets/29/AM2716B-AM2732B.pdf p.6` therefore points to the section
  `## PDF page 6` of `29/AM2716B-AM2732B.md`.
- A section transcribes the text and the tables of its page. A pinout is a table
  `Pin | Signal | Signal | Pin`. A figure is a line `Figure: <caption>`, followed by the labels and
  the values that the figure shows.
- An active-low signal is written with a slash, for example `/CE`, `/OE` and `/PGM`.
- `[unreadable: <what>]` marks a value that the scan does not show clearly.
  `[uncertain: <value>]` marks a value that is only partly clear. Do not use a marked value as a
  fact. Get a better copy of the document.

A transcription covers only the cited pages. A page is cited when a firmware test, a firmware
datasheet model or a meta-repository pin map refers to it. A page reference in a comment is a
citation: `p.8` in a comment that starts with `Memory_Datasheets/37/MBM28F010.pdf` cites PDF page
8. The PDF stays the source: if a transcription and its PDF page do not agree, the PDF is correct. `tests/test_datasheet_transcriptions.py` checks the
structure of each transcription against `Index.csv`.

## Parts in both layouts

These parts have a document in both layouts. The documents are different revisions. Both stay,
because the old citations use the flat file.

| Part | Flat file | `Memory_Datasheets/` file |
|---|---|---|
| AT28C256 | `AT28C256.pdf`, Microchip DS20006386B, 32 pages | `06/AT28C256.pdf`, Atmel 0006F, 15 pages |
| X2864A | `X2864A.pdf`, 8 pages | `05/X2864A.pdf`, Xicor 1985 data book, 7 pages |
| MX27C4000 | `MX27C4000.pdf`, REV. 2.0, Feb. 1993, 9 pages | `26/MX27C4000A.pdf` (the A version), REV. 1.6, Jul. 2001, 15 pages |

A datasheet is a copy of a third-party document. Do not edit it. To replace one, add the new
document and keep the old one while a test cites it.
