"""
Project Name: Firestarter
Copyright (c) 2025 Henrik Olsson

Permission is hereby granted under MIT license.

Standalone invariant pin: every FIRESTARTER_*_URL endpoint constant in
`firestarter/constants.py` must address `henols/firestarter_fw/`, the
firmware repository's slug, independently of any other test in this suite.

The derived fixtures in `tests/test_firmware_install.py` build their
pagination `next_url` values from the constants, so they track whatever the
constants say and cannot catch a wrong slug. A live network check is no
substitute either: GitHub redirects a renamed repository's earlier slug and
returns the same release data.

Each assertion checks that the constant contains the slug with a trailing
slash, so a value that ends at the bare repository name cannot satisfy it.
Each checks the slug, not the full URL, so a new path segment (such as the
`{tag}` template on `FIRESTARTER_RELEASE_BY_TAG_URL`) does not break it.
The three constants are imported by name, so a removed or renamed constant
fails collection. Each constant has its own test function, so a failure
names the constant.
"""

from firestarter.constants import (
    FIRESTARTER_RELEASE_BY_TAG_URL,
    FIRESTARTER_RELEASE_URL,
    FIRESTARTER_RELEASES_URL,
)

_RENAMED_SLUG = "henols/firestarter_fw/"


def test_firestarter_release_url_addresses_renamed_slug():
    """FIRESTARTER_RELEASE_URL must address henols/firestarter_fw/."""
    assert _RENAMED_SLUG in FIRESTARTER_RELEASE_URL, (
        f"FIRESTARTER_RELEASE_URL does not address {_RENAMED_SLUG!r}: "
        f"{FIRESTARTER_RELEASE_URL!r}"
    )


def test_firestarter_releases_url_addresses_renamed_slug():
    """FIRESTARTER_RELEASES_URL must address henols/firestarter_fw/."""
    assert _RENAMED_SLUG in FIRESTARTER_RELEASES_URL, (
        f"FIRESTARTER_RELEASES_URL does not address {_RENAMED_SLUG!r}: "
        f"{FIRESTARTER_RELEASES_URL!r}"
    )


def test_firestarter_release_by_tag_url_addresses_renamed_slug():
    """FIRESTARTER_RELEASE_BY_TAG_URL must address henols/firestarter_fw/."""
    assert _RENAMED_SLUG in FIRESTARTER_RELEASE_BY_TAG_URL, (
        f"FIRESTARTER_RELEASE_BY_TAG_URL does not address {_RENAMED_SLUG!r}: "
        f"{FIRESTARTER_RELEASE_BY_TAG_URL!r}"
    )
