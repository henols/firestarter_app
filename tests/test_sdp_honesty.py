"""Tests for `firestarter/sdp_honesty.py` -- the SDP honesty caveat and the
unknown-command-to-outdated-firmware mapping, exercised directly against the
helper.

FALSE-GREEN TRAP: with a pure wording helper, the false-green is asserting
that `emission_summary` or `map_unknown_cmd_to_outdated` merely *exist*, or
return *something*, instead of asserting on the actual returned string,
which is what every test below does.

What these tests prove, and do not prove: they pin the **wording** of the
honesty caveat and the outdated-firmware mapping. They drive no CLI
surface, so they do not prove that the wording reaches a console.
"""

from __future__ import annotations

import re

from firestarter.exceptions import EpromOperationError
from firestarter.messages import MSG_ERR_TIMEOUT, MSG_ERR_UNKNOWN_CMD
from firestarter.sdp_honesty import (
    emission_summary,
    map_unknown_cmd_to_outdated,
    map_unknown_cmd_to_outdated_for_operation,
    unreadable_state_caveat,
)

# Allowed 0x0D chip (AT28C256) -- the tests below use it to exercise the
# helper.
_ALLOWED_CHIP = "AT28C256"


def test_summary_line_carries_the_unreadable_state_caveat_on_both_directions() -> None:
    """Symmetry matters because firmware's `0x5F`
    (`MSG_INFO_SDP_UNLOCK_DONE_US`) frame carries no honesty caveat where
    `0x61` (`MSG_INFO_SDP_LOCK_DONE_US`) does -- so the host summary line is
    the ONLY carrier of the caveat on the unlock direction.

    One function, `sdp_honesty.emission_summary`, composes both directions'
    summary line, so there is no second code path that could drift from the
    first."""
    enable_line = emission_summary("enable", _ALLOWED_CHIP)
    disable_line = emission_summary("disable", _ALLOWED_CHIP)
    assert "cannot be read back" in enable_line
    assert "cannot be read back" in disable_line


def test_summary_line_carries_no_duration_figure() -> None:
    """The host summary line itself contains no microsecond unit and no
    digit-plus-unit duration token. `sdp_honesty.emission_summary` returns
    exactly the host's own line.

    This is mechanically enforced, not merely a discipline:
    `get_response()` filters the entire INFO band (`NON_RESPONSE_PREFIXES =
    ["INFO", "DEBUG"]`) out at `serial_comm.py:424`, so the operation layer
    literally cannot see the firmware's duration frame to plumb a figure
    through even if someone tried."""
    summary_line = emission_summary("enable", _ALLOWED_CHIP)
    assert not re.search(r"\d+\s*(us|µs|ms|s)\b", summary_line, re.IGNORECASE), (
        summary_line
    )


def test_no_fabricated_lock_state_boolean_in_the_report() -> None:
    """The outcome sentence is framed as "the sequence was emitted" plus the
    caveat -- a positive framing assertion, not a brittle forbidden-substring
    word-list, so this leg does not rot as wording evolves. The honesty is
    in the message text, never in a status a caller could misread as a
    state claim."""
    summary_line = emission_summary("enable", _ALLOWED_CHIP)
    assert "was emitted" in summary_line
    assert "cannot be read back" in summary_line
    assert "not a claim about the chip's actual state" in summary_line


def test_firmware_too_old_is_reported_when_unknown_cmd_comes_back() -> None:
    """The mapping keys on the message **id**, not the text. This is the
    command half of the asymmetry -- an unknown COMMAND produces an error and
    is detectable, whereas an unknown flag BIT produces silence, which is
    why the flag half needs an ack requirement instead.

    `sdp_honesty.map_unknown_cmd_to_outdated` takes a constructed (not
    raised) `EpromOperationError` and returns a constructed-but-not-raised
    `FirmwareOutdatedError | None`. A second, negative leg proves the mapper
    actually discriminates by `error_code` instead of always mapping -- a
    different code (`MSG_ERR_TIMEOUT`) must map to `None`."""
    exc = EpromOperationError("Unknown command: 9", error_code=MSG_ERR_UNKNOWN_CMD)
    outdated = map_unknown_cmd_to_outdated(exc, "enable", _ALLOWED_CHIP)
    assert outdated is not None
    assert "firestarter fw --install" in str(outdated), str(outdated)
    assert (
        "outdated" in str(outdated).lower()
        or "does not implement" in str(outdated).lower()
    )

    other_exc = EpromOperationError("Timed out", error_code=MSG_ERR_TIMEOUT)
    assert map_unknown_cmd_to_outdated(other_exc, "enable", _ALLOWED_CHIP) is None


def test_unreadable_state_caveat_text_is_unchanged_by_the_additive_extension() -> None:
    """Pinned literal: the caveat wording is byte-identical to this text."""
    assert unreadable_state_caveat() == (
        "The resulting protection state cannot be read back on this chip "
        "family, so this is not a claim about the chip's actual state."
    )


def test_emission_summary_both_directions_are_unchanged_by_the_additive_extension() -> (
    None
):
    """Pinned literal on both directions, same discipline as the leg
    above."""
    assert emission_summary("enable", _ALLOWED_CHIP) == (
        "SDP enable sequence for AT28C256 was emitted. "
        "The resulting protection state cannot be read back on this chip "
        "family, so this is not a claim about the chip's actual state."
    )
    assert emission_summary("disable", _ALLOWED_CHIP) == (
        "SDP disable sequence for AT28C256 was emitted. "
        "The resulting protection state cannot be read back on this chip "
        "family, so this is not a claim about the chip's actual state."
    )


def test_operation_sibling_maps_unknown_cmd_and_returns_rather_than_raises() -> None:
    """`map_unknown_cmd_to_outdated_for_operation` mirrors its sibling's
    keying exactly: `MSG_ERR_UNKNOWN_CMD` maps to a constructed (never
    raised) `FirmwareOutdatedError`; a different `error_code` -- the
    negative control -- maps to `None`. Calling it outside a
    `pytest.raises` block is itself part of the proof that it returns
    rather than raises: a raise here would abort the test with an
    unhandled exception instead of reaching the assertions below."""
    exc = EpromOperationError("Unknown command: 16", error_code=MSG_ERR_UNKNOWN_CMD)
    outdated = map_unknown_cmd_to_outdated_for_operation(
        exc, "lock-status query", _ALLOWED_CHIP
    )
    assert outdated is not None
    assert "firestarter fw --install" in str(outdated), str(outdated)

    other_exc = EpromOperationError("Timed out", error_code=MSG_ERR_TIMEOUT)
    assert (
        map_unknown_cmd_to_outdated_for_operation(
            other_exc, "lock-status query", _ALLOWED_CHIP
        )
        is None
    )

    no_code_exc = EpromOperationError("x", error_code=None)
    assert (
        map_unknown_cmd_to_outdated_for_operation(
            no_code_exc, "lock-status query", _ALLOWED_CHIP
        )
        is None
    )


def test_operation_sibling_generalises_the_label_away_from_the_literal_sdp() -> None:
    """The returned message names the given operation label and, for a non-SDP
    label, does NOT contain the literal substring `SDP` -- unlike its
    sibling `map_unknown_cmd_to_outdated`, which always says `SDP {mode}`.
    """
    exc = EpromOperationError("Unknown command: 16", error_code=MSG_ERR_UNKNOWN_CMD)
    outdated = map_unknown_cmd_to_outdated_for_operation(
        exc, "lock-status query", _ALLOWED_CHIP
    )
    assert outdated is not None
    message = str(outdated)
    assert "lock-status query" in message, message
    assert "SDP" not in message, message
