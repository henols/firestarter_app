# Datasheets

This folder holds the datasheets that the chip database decodes and that the chip protocol tests
cite ([firestarter_protocol_tests](https://github.com/henols/firestarter_protocol_tests)). Git keeps
these files out of the published package (`MANIFEST.in` prunes `datasheets`).

## Layouts

The folder has two layouts.

- **Flat files.** One PDF for each part, for example `M27C512.pdf`. The protocol tests cite these
  files by name only, for example `M27C512.pdf p.7`.
- **`Memory_Datasheets/`.** Numbered folders `01` to `48`. One folder holds the documents for one
  row of the original source table. A protocol test cites a file in this folder by its path below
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
