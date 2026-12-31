"""
Project Name: Firestarter
Copyright (c) 2026 Henrik Olsson

Permission is hereby granted under MIT license.

Which database row a chip name selects.

A part number can name rows of several manufacturers, and a mode-annotated
name such as "DS1220(TEST)" shares its stripped form with "DS1220(RW)". The
rows program differently (VPP, algorithm, chip ID, pulse width), so every row
must be reachable by some name, an exact name must select its own row, and an
unqualified name that selects rows that program differently is refused by
every hardware command.
"""

import logging
from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from firestarter.chip_resolver import resolve_chip
from firestarter.cli_handlers import _canonical_part_number, _complete_eprom, cli
from firestarter.command_frame import KEY_PULSE_DELAY
from firestarter.constants import CHIP_VCC_KEY
from firestarter.eprom_info import print_eprom_list_table
from firestarter.eprom_operations import EpromOperator
from firestarter.exceptions import AmbiguousChipNameError
from firestarter.ic_layout import EpromSpecBuilder

from .conftest import make_app_context
from .plan_corpus import REAL_DB, all_rows


def _wire(manufacturer, chip):
    return REAL_DB.convert_to_programmer(REAL_DB.map_chip_record(chip, manufacturer))


def _resolved(manufacturer, chip):
    return {**_wire(manufacturer, chip), CHIP_VCC_KEY: chip["electrical"]["vcc_mv"]}


def test_every_alias_of_every_row_has_a_name_that_selects_that_row_alone():
    unreachable = []
    for manufacturer, chip in all_rows(REAL_DB):
        for alias in chip["part_number"].split(","):
            name = REAL_DB.qualified_chip_name(alias, chip, manufacturer)
            matches = REAL_DB.find_chip_configs(name)
            if " " in name or len(matches) != 1 or matches[0][0] is not chip:
                unreachable.append(name)
    assert not unreachable


def test_a_full_comma_joined_part_number_still_selects_its_row():
    """Callers such as the dev test plan corpus pass the whole field."""
    missing = [
        chip["part_number"]
        for _, chip in all_rows(REAL_DB)
        if "," in chip["part_number"]
        and REAL_DB.get_eprom_config(chip["part_number"])[0] is None
    ]
    assert not missing


def test_an_annotated_name_selects_its_own_row():
    """'DS1220(TEST)' must not select the '(RW)' row that the stripped name
    'DS1220' matches first."""
    wrong = []
    for manufacturer, chip in all_rows(REAL_DB):
        for alias in (a.strip() for a in chip["part_number"].split(",")):
            selected, _ = REAL_DB.get_eprom_config(alias)
            if alias.lower() not in (
                a.strip().lower() for a in selected["part_number"].split(",")
            ):
                wrong.append(f"{alias} -> {selected['part_number']}")
    assert not wrong


def test_an_annotated_name_was_shadowed_before_this_rule():
    # Non-vacuity: the database has a stripped-name collision for the rule
    # above to resolve.
    assert len(REAL_DB.find_chip_configs("DS1220")) > 1
    assert REAL_DB.get_eprom_config("DS1220(TEST)")[0]["part_number"] == "DS1220(TEST)"


def test_an_unqualified_name_keeps_the_first_row_in_database_order():
    """An exact name selects the first row that carries it."""
    # The first row, in database order, that carries each alias.
    first_by_alias: dict[str, tuple[str, dict]] = {}
    for m, c in all_rows(REAL_DB):
        for a in c["part_number"].split(","):
            first_by_alias.setdefault(a.strip().lower(), (m, c))
    for _manufacturer, chip in all_rows(REAL_DB):
        for alias in (a.strip() for a in chip["part_number"].split(",")):
            first = first_by_alias[alias.lower()]
            selected, selected_manufacturer = REAL_DB.get_eprom_config(alias)
            assert (selected_manufacturer, selected) == first, alias


def test_the_manufacturer_qualifier_ignores_case_and_refuses_a_stranger():
    assert REAL_DB.get_eprom_config("m2732a@st")[1] == "ST"
    assert REAL_DB.get_eprom_config("M2732A@NOBODY") == (None, None)


def test_a_manufacturer_prefix_selects_the_one_manufacturer_it_starts():
    assert REAL_DB.get_eprom_config("27C128@MICROCHIP")[1] == "MICROCHIP memory"
    # An exact name wins over a prefix: ST, not Standard SRAM.
    assert REAL_DB.resolve_manufacturer("st") == "ST"
    # A prefix of more than one manufacturer selects none.
    assert REAL_DB.get_eprom_config("M2732A@S") == (None, None)


def test_a_qualified_name_programs_with_that_manufacturers_row():
    st_chip = next(c for c in REAL_DB.proms["ST"] if c["part_number"] == "M2732A")
    intel_chip = next(c for c in REAL_DB.proms["INTEL"] if "M2732A" in c["part_number"])
    qualified = resolve_chip("M2732A@ST", db=REAL_DB)
    assert qualified == _resolved("ST", st_chip)
    assert qualified["vpp_mv"] != _wire("INTEL", intel_chip)["vpp_mv"]


@pytest.mark.parametrize("name", ["M2732A", "27C256", "DS1220"])
def test_an_ambiguous_name_is_refused_and_each_choice_named(name):
    with pytest.raises(AmbiguousChipNameError) as exc:
        resolve_chip(name, db=REAL_DB)
    choices = [
        REAL_DB.qualified_chip_name(name, *REAL_DB.get_eprom_config(name)),
        *REAL_DB.ambiguous_alternatives(name),
    ]
    assert len(choices) > 1
    for choice in choices:
        assert f"'{choice}'" in str(exc.value)


@pytest.mark.parametrize("name", ["W27C512", "M2732A@ST", "DS1220(TEST)"])
def test_a_name_that_selects_one_programming_is_accepted(name):
    assert resolve_chip(name, db=REAL_DB)


@pytest.mark.parametrize(
    ("name", "pulse_us"), [("NM27C020", 50), ("NM27LV020", 100), ("NM27P020", 100)]
)
def test_a_split_row_leaves_each_bare_name_one_programming(name, pulse_us):
    """The NM27C020 leaves the FAIRCHILD row it shared with the NM27LV020 and
    the NM27P020, so each bare name selects one programming and is accepted."""
    assert resolve_chip(name, db=REAL_DB)[KEY_PULSE_DELAY] == pulse_us


def _invoke(args):
    operator = Mock(spec=EpromOperator)
    operator.read_eprom.return_value = True
    app = make_app_context(eprom_operator=operator)
    return CliRunner().invoke(cli, args, obj=app), operator


def test_a_hardware_command_refuses_an_ambiguous_name_before_the_operator():
    result, operator = _invoke(["read", "M2732A"])
    assert result.exit_code == 1, result.output
    assert "'M2732A@ST'" in result.output
    assert operator.method_calls == []


def test_a_hardware_command_runs_with_the_qualified_name():
    result, operator = _invoke(["read", "M2732A@ST"])
    assert result.exit_code == 0, result.output
    st_chip = next(c for c in REAL_DB.proms["ST"] if c["part_number"] == "M2732A")
    sent = operator.read_eprom.call_args.args[1]
    assert sent["vpp_mv"] == _wire("ST", st_chip)["vpp_mv"]


def test_info_shows_an_ambiguous_name_and_names_the_others(caplog):
    with caplog.at_level(logging.WARNING):
        result, _ = _invoke(["info", "M2732A"])
    assert result.exit_code == 0, result.output
    assert "'M2732A@ST'" in caplog.text


def test_the_list_table_marks_rows_that_need_a_qualifier(caplog):
    rows = REAL_DB.search_eprom("27C256")
    with caplog.at_level(logging.INFO):
        print_eprom_list_table(
            rows,
            EpromSpecBuilder(REAL_DB),
            REAL_DB.names_needing_qualifier(),
        )
    assert "27C256*" in caplog.text
    assert "e.g. 27C256@" in caplog.text


def test_completion_offers_the_qualified_names():
    offered = [item.value for item in _complete_eprom(None, None, "M2732")]
    assert {"M2732A@INTEL", "M2732A@ST", "M2732A@SGS-THOMSON"} <= set(offered)
    assert "M2732A" not in offered


def test_completion_offers_each_alias_on_its_own():
    """A row whose part_number lists several aliases gives one name each."""
    offered = [item.value for item in _complete_eprom(None, None, "W27")]
    assert {"W27C512", "W27E512"} <= set(offered)
    assert not any("," in name for name in offered)


def test_alternatives_leave_out_rows_that_program_the_same():
    """A name matching several rows with one wire dict needs no choice."""
    for name in ("M2732A", "27C256", "DS1220"):
        chosen = _wire(*reversed(REAL_DB.get_eprom_config(name)))
        for alternative in REAL_DB.ambiguous_alternatives(name):
            chip, manufacturer = REAL_DB.get_eprom_config(alternative)
            assert _wire(manufacturer, chip) != chosen, alternative


def test_the_report_name_leaves_out_the_qualifier():
    assert _canonical_part_number("M2732A", "M2732A@ST") == "M2732A"
