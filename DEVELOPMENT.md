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

`tools/build_db.py` downloads the latest chip catalog (`infoic.xml`, the upstream default branch)
and writes the database. The files in `tools/` that add to it have the shape of
`chip_database.json`: `{"MANUFACTURER": [row, ...]}`, sorted, and a row holds the `part_number` of
the generated row and only the fields it sets:

- `tools/extra_chips.json`: full rows of chips that `infoic.xml` does not have.
- `tools/chip_overrides.json`: the corrected value of a generated field.
- `tools/command_cycles.json`: `programming.unlock_addresses` of a protocol `0x06` chip that takes
  its command cycles at 555h/2AAh.
- `tools/margin_mode.json`: `programming.margin_mode` of a protocol `0x07`/`0x08` chip.
- `tools/software_chip_erase.json`: `programming.software_chip_erase` of a protocol `0x0D` chip
  that decodes the six-byte software chip erase. Only those `0x0D` chips can be erased.
- `tools/no_dip_names.json`: names that have no DIP package.

When the generator prints a `REDUNDANT:` line, the decode now gives that override value: remove it
from `tools/chip_overrides.json`. Commit the regenerated database together with the change.

[tools/DECODE-NOTES.md](tools/DECODE-NOTES.md) tells you how the generator decodes each field.

## Generated files

Do not edit these files. Change the source, run the generator, and commit the result.

| File | Source | Generator |
|---|---|---|
| `firestarter/data/chip_database.json` | `infoic.xml`, `firestarter/data/pinouts.json` and the JSON files of `tools/` | `python tools/build_db.py` |
| `firestarter/messages.py` | `tools/catalog/messages.toml` in the meta repository | `tools/catalog/sync_to_subrepos.sh` in the meta repository |
| `firestarter/command_frame.py`, `tests/golden/command_vectors.json` | `tools/protocol/command_frame.toml` in the meta repository | `tools/protocol/sync_to_subrepos.sh` in the meta repository |
| `firestarter/eprom_rows.py` | `tools/protocol/eprom_rows.toml` in the meta repository | `tools/protocol/sync_to_subrepos.sh` in the meta repository |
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
