<p align="left"><img src="https://raw.githubusercontent.com/henols/firestarter/main/images/branding/firestarter_logo_horizontal.png" alt="Firestarter EPROM Programmer" width="400"></p>

# Development

This document tells you how to work on the Firestarter CLI. To use the CLI, refer to the
[Firestarter wiki](https://github.com/henols/firestarter/wiki).

## Set up

The lowest Python that the CLI supports is `requires-python` in `pyproject.toml`. CI uses the
`python-version` in `.github/workflows/ci.yml`.

```bash
git clone https://github.com/henols/firestarter_app.git
cd firestarter_app
pip install -e '.[test]'
```

## Run the checks

CI runs these commands:

```bash
ruff check firestarter/ tests/
ruff format --check firestarter/ tests/
FIRESTARTER_DEV_TOOLS=1 pytest tests/
```

Set `FIRESTARTER_DEV_TOOLS=1` for the tests. Many tests use the `dev` commands, and a stable
version shows only `dev read` and `dev test` without it.

A later Python can give results that are different from CI. Run the tests on the CI version
before you trust them.

## The chip database

`firestarter/data/chip_database.json` is generated. Do not edit it.

```bash
python tools/build_db.py
```

`tools/build_db.py` downloads the latest chip catalog (`infoic.xml`, upstream master) and writes the
database. To add a chip that `infoic.xml` does not have, edit `tools/extra_chips.json`. To correct
a generated value, add an entry with a datasheet citation to `tools/datasheet_overrides.json`.
For a protocol `0x06` chip whose datasheet gives the command cycles at 555h/2AAh, add an entry to
`tools/command_cycles.json`.
Commit the regenerated database together with the change.

[tools/DECODE-NOTES.md](tools/DECODE-NOTES.md) tells you how the generator decodes each field.

`tests/test_datasheet_pinouts.py` checks the pin map of each database row against the DIP pinout of
its datasheet (`tests/golden/datasheet_pinouts.json`). A difference fails the test. A difference
only at a pin that the shield cannot serve is a warning that names the shield issue of the pinout.
A row that differs now is in `KNOWN_FINDINGS`, as a strict expected failure: remove the entry when
the row is fixed. To add or correct a datasheet pinout, edit `tools/pinmap/pinouts.toml` in the meta
repository.

## Generated files

Do not edit these files. Change the source, run the generator, and commit the result.

| File | Source | Generator |
|---|---|---|
| `firestarter/data/chip_database.json` | `infoic.xml`, `tools/extra_chips.json`, `tools/datasheet_overrides.json`, `firestarter/data/pinouts.json` | `python tools/build_db.py` |
| `firestarter/messages.py` | `tools/catalog/messages.toml` in the meta repository | `tools/catalog/sync_to_subrepos.sh` in the meta repository |
| `firestarter/command_frame.py`, `tests/golden/command_vectors.json` | `tools/protocol/command_frame.toml` in the meta repository | `tools/protocol/sync_to_subrepos.sh` in the meta repository |
| `firestarter/eprom_rows.py` | `tools/protocol/eprom_rows.toml` in the meta repository | `tools/protocol/sync_to_subrepos.sh` in the meta repository |
| `tests/golden/datasheet_pinouts.json` | `tools/pinmap/pinouts.toml` in the meta repository | `tools/pinmap/sync_pinouts.sh` in the meta repository |
| `firestarter/protocols.py` | `tools/protocol/protocols.toml` in the meta repository | `tools/protocol/sync_to_subrepos.sh` in the meta repository |

`firestarter/data/pinouts.json` holds the pin maps. You edit it by hand. After a change, run
`build_db.py`, then make the firmware SDP test header again:

```bash
python tools/gen_sdp_bus_config.py --target ../firestarter_fw/test/native/avr/_shared/sdp_bus_config.h
```

The meta repository [DEVELOPMENT.md](https://github.com/henols/firestarter/blob/main/DEVELOPMENT.md)
tells you how to run its generators.

## Releases

All work goes to `main` through pull requests. A merge publishes nothing. A release happens only
when a maintainer pushes a version tag on `main`: `X.Y.ZbN` publishes a pre-release and `X.Y.Z` a
stable release, to GitHub and PyPI. The tag is the version; no file holds it. The
[release runbook](https://github.com/henols/firestarter/blob/main/RELEASING.md) tells how to
make a release.

## Pull requests

Send pull requests to this repository. Report problems in the
[project issue tracker](https://github.com/henols/firestarter/issues). The wiki
[Contributing](https://github.com/henols/firestarter/wiki/Contributing) page has the rules.
