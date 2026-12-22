"""
Project Name: Firestarter
Copyright (c) 2024 Henrik Olsson

Permission is hereby granted under MIT license.

Error-handling characterization suite.

build_arg_flags reads `getattr(args, "force", False)`, not `"force" in args`.
  argparse.Namespace supports `__contains__` (coincidentally), but any plain
  Python object lacking `__contains__` raises TypeError, and Click-provided
  objects are not argparse.Namespace.

EpromOperationError is not logged as a communication error. It means the
  firmware executed the command and reported a hardware failure — the serial
  link is healthy. Only SerialError / SerialTimeoutError are logged as
  "Communication error during <op>".
"""

import logging

from firestarter.cli_handlers import build_arg_flags
from firestarter.constants import FLAG_FORCE
from firestarter.messages import MSG_ERR_SETUP

from .conftest import build_frame


def test_build_arg_flags_force_truthiness_not_existence():
    """build_arg_flags uses getattr(args, 'force', False) — not 'force' in
    args. The 'in' operator raises TypeError on non-Namespace objects (e.g. a
    plain class, as Click provides). With the getattr pattern, force=False
    -> FLAG_FORCE is NOT set.
    """

    class PlainArgs:
        """Non-Namespace args object — 'in' operator raises TypeError on this.

        argparse.Namespace implements __contains__ (via vars(ns).__contains__),
        so `"force" in args` works coincidentally for argparse. But a plain
        Python class has no __contains__, making `"force" in args` raise
        TypeError: argument of type 'PlainArgs' is not iterable.
        """

        blank_check = True
        verbose = False
        vpe_as_vpp = False
        force = False  # force is False — FLAG_FORCE should NOT be set

    flags = build_arg_flags(PlainArgs())
    assert (flags & FLAG_FORCE) == 0  # force=False => FLAG_FORCE not set


def test_eprom_operation_error_not_labeled_as_communication_error(
    make_comm, fake_serial, caplog
):
    """When firmware reports an operational error (EpromOperationError
    raised inside _run_state_machine), it must be logged as "Programmer error
    during <op>" — NOT as "Communication error during <op>", which implies a
    serial transport failure when the transport is actually healthy.

    The _execute_phase helper raises EpromOperationError when it receives a
    firmware ERROR: response. _run_state_machine handles SerialError /
    SerialTimeoutError (true transport failures) apart from
    EpromOperationError, a firmware-level programmer error.
    """
    from firestarter.config import ConfigManager
    from firestarter.eprom_operations import EpromOperator

    # Build an EpromOperator with the fake serial injected
    config = ConfigManager()
    operator = EpromOperator(config)
    operator.comm = make_comm()  # fake comm wired to fake_serial

    # Feed an ERROR response frame so _execute_phase raises EpromOperationError.
    # MSG_ERR_SETUP (0xA2) has no parameters — simplest error that goes through
    # the _execute_phase -> EpromOperationError -> _run_state_machine except path.
    fake_serial.feed(build_frame(MSG_ERR_SETUP, b""))

    with caplog.at_level(logging.ERROR, logger="EpromOperator"):
        _result, _msg = operator._run_state_machine("test_operation")

    comm_error_logged = any(
        "Communication error" in record.message for record in caplog.records
    )
    assert not comm_error_logged, (
        "EpromOperationError must NOT be logged as 'Communication error'; "
        "it is a programmer/hardware error, not a transport failure. "
        "Fix: split the except clause in _run_state_machine."
    )
    assert "Programmer error during test_operation" in caplog.text, caplog.text
