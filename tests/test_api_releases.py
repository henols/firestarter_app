"""The firmware release helpers of firestarter.api: no port, no network."""

import pytest

from firestarter import api, usb_boards


def _release(version, boards=("uno", "leonardo", "micropetal")):
    return {
        "version": version,
        "tag": version,
        "channel": "prerelease" if "b" in version or "rc" in version else "stable",
        "published": "2026-12-22T10:00:00+01:00",
        "boards": list(boards),
        "assets": {b: f"https://example.invalid/{b}.hex" for b in boards},
    }


@pytest.mark.parametrize(
    ("version", "current", "newer"),
    [
        ("3.3.2", "3.3.1", True),
        ("3.3.2", "3.3.2", False),
        ("3.3.1", "3.3.2", False),
        ("3.3.2", "3.3.2b8", True),  # the stable release is newer than its betas
        ("3.3.2b8", "3.3.2b8.dev4", True),
        ("3.3.2rc1", "3.3.2b9", True),
        ("3.3.2", None, True),  # nothing installed
        ("not-a-version", "3.3.1", False),
        ("3.3.2", "garbage", False),
    ],
)
def test_is_newer_firmware(version, current, newer):
    assert api.is_newer_firmware(version, current) is newer


def test_newer_release_is_the_newest_newer_one_for_the_board():
    releases = [
        _release("3.3.3b1"),
        _release("3.3.2", boards=("uno",)),
        _release("3.3.1"),
    ]
    assert api.newer_release("3.3.1", releases)["version"] == "3.3.3b1"
    assert api.newer_release("3.3.1", releases[1:], board="uno")["version"] == "3.3.2"
    assert api.newer_release("3.3.1", releases[1:], board="leonardo") is None
    assert api.newer_release("3.3.3b1", releases) is None
    assert api.newer_release(None, releases, board="micropetal")["version"] == "3.3.3b1"


def test_newer_release_does_not_trust_the_list_order():
    releases = [_release("3.3.1"), _release("3.3.3"), _release("3.3.2")]
    assert api.newer_release("3.3.0", releases)["version"] == "3.3.3"


def test_default_release_channel_follows_the_build(monkeypatch):
    from firestarter.api import releases

    monkeypatch.setattr(releases, "is_prerelease_build", lambda: True)
    assert api.default_release_channel() == "all"
    monkeypatch.setattr(releases, "is_prerelease_build", lambda: False)
    assert api.default_release_channel() == "stable"


@pytest.mark.parametrize(
    ("board", "usb_kind", "empty"),
    [
        ("uno", None, True),
        ("uno328pb", None, True),
        ("leonardo", None, False),
        ("micropetal", None, False),
        ("uno", usb_boards.KIND_LEONARDO, True),  # the firmware's board name decides
        (None, usb_boards.KIND_UNO, True),
        (None, usb_boards.KIND_SERIAL_BRIDGE, True),
        (None, None, True),  # an unknown board is treated as an Uno
        (None, usb_boards.KIND_LEONARDO, False),
        (None, usb_boards.KIND_FIRESTARTER, False),
        (None, usb_boards.KIND_LOADER, False),
    ],
)
def test_install_needs_empty_socket(board, usb_kind, empty):
    assert api.install_needs_empty_socket(board, usb_kind) is empty


def test_every_firmware_board_has_a_socket_rule():
    """A new board must be named in the rule, not fall through to the Uno default."""
    from firestarter.api.releases import _SERIAL_ON_IO_BOARDS

    native = {"leonardo", "micropetal"}
    for board in api.FIRMWARE_BOARDS:
        assert board in _SERIAL_ON_IO_BOARDS | native, board
