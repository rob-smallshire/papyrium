"""LX800Interpreter: the rules read from the LX-800's firmware."""

import pytest

from papyrium.core.page import inches
from papyrium.model.epson_lx800 import EpsonLX800

PICA = inches(1) // 10
LINE = inches(1) // 6
CR_LF = b"\r\n"


def _pages(data, **options):
    interpreter = EpsonLX800(name="epson-lx800", **options).create_interpreter()
    return interpreter.feed(data) + interpreter.finish()


def _dots(data, **options):
    return [set(page.dots) for page in _pages(data, **options)]


def _marks(data, **options):
    """Each character printed, with its column in pica and its line."""
    page = _pages(data, **options)[0]
    marks = [mark for mark in page.text if mark.character != " "]
    left, top = inches(3) // 4, inches(19) // 36
    return {mark.character: ((mark.x - left) / PICA, (mark.y - top) / LINE) for mark in marks}


@pytest.mark.parametrize(
    "command", [b"$\x2c\x00", b"\\\x2c\x00", b" A", b"Ix", b"iA", b"jA", b"pA", b"rA", b"wA"]
)
def test_reads_and_ignores_the_arguments_of_other_printers_commands(command):
    assert _dots(b"AB\x1b" + command + b"CD\r\n") == _dots(b"ABCD\r\n")


def test_drops_a_command_whose_on_off_argument_is_neither():
    assert _dots(b"\x1bW1\x1bW\x05A") == _dots(b"\x1bW\x01A")


def test_a_control_code_after_esc_does_the_same_as_alone():
    assert _dots(b"A\x1b\r\x1b\nB") == _dots(b"A\r\nB")


# -- Tabs -----------------------------------------------------------------


def test_default_tab_stops_follow_the_pitch():
    assert _marks(b"\tA")["A"] == (8, 0)
    assert _marks(b"\x1bM\tA")["A"] == pytest.approx((8 * 10 / 12, 0))


def test_left_margin_restores_the_default_tab_stops():
    assert _marks(b"\x1bD\x03\x00\x1bl\x02\tA")["A"] == (10, 0)


def test_right_margin_keeps_the_tab_stops():
    assert _marks(b"\x1bD\x03\x00\x1bQ\x28\tA")["A"] == (3, 0)


def test_regular_vertical_stops_turn_off_the_list_of_horizontal_ones():
    # One flag serves both, and no regular horizontal stops are set.
    assert _marks(b"\x1bD\x05\x00\x1be\x01\x02\tA")["A"] == (0, 0)


def test_vertical_tab_is_a_line_feed_without_stops():
    assert _marks(b"\x0bA")["A"] == (0, 1)


def test_vertical_tab_to_regular_and_listed_stops():
    assert _marks(b"\x1be\x01\x05\x0bA")["A"] == (0, 5)
    assert _marks(b"\x1bB\x04\x07\x00\x0b\x0bA")["A"] == (0, 7)


def test_vertical_tab_only_returns_the_carriage_once_its_stops_are_cleared():
    assert _marks(b"AB\x1bB\x00\x0bC")["C"] == (0, 0)


def test_skip_moves_rather_than_printing_spaces():
    assert _dots(b"\x1b-1\x1bf\x00\x05\x1b-0A") == _dots(b"     A")
    assert _marks(b"AB\x1bf\x00\x7fC")["C"] == (0, 1)


# -- Lines ----------------------------------------------------------------


def test_only_a_line_feed_ends_one_line_double_width():
    assert _marks(b"\x0eA\rBC")["C"] == (2, 0)
    assert _marks(b"\x0eA\r\nBC")["C"] == (1, 1)


def test_condensed_lines_hold_137_characters_unless_the_switch_chose_condensed():
    last = b"\x0f" + b" " * 136 + b"A"
    assert _marks(last)["A"][1] == 0
    assert _marks(last, condensed=True)["A"][1] == 1


def test_emphasized_prints_in_elite():
    assert _dots(b"\x1bM\x1bEA") != _dots(b"\x1bMA")


def test_near_letter_quality_prints_in_elite():
    assert _marks(b"\x1bx1\x1bMAB")["B"] == pytest.approx((10 / 12, 0))


# -- Justification ----------------------------------------------------------


def test_choosing_a_justification_starts_a_new_line():
    assert _marks(b"A\x1ba\x00B") == {"A": (0, 0), "B": (0, 1)}


def test_justifies_draft():
    assert _marks(b"\x1ba\x02A\r\n")["A"] == (79, 1)


def test_full_justification_spreads_a_short_line_only_if_three_quarters_full():
    assert _marks(b"\x1ba\x03A" + b"x" * 50 + b" B\r\n")["B"] == (52, 1)
    assert _marks(b"\x1ba\x03A" + b"x" * 60 + b" B\r\n")["B"] == (79, 1)


# -- Download characters --------------------------------------------------

BAR = b"\x1b&\x00::" + b"\x80" + b"\xff" + b"\x00" * 10
NLQ_BAR = b"\x1b&\x00::" + b"\x00\x0c\x00" + b"\xff\xff\xc0" + b"\x00" * 33


def test_the_user_set_takes_one_argument_and_replaces_only_its_six_codes():
    assert _marks(BAR + b"\x1b%1AB")["A"] == (0, 0)
    assert _dots(BAR + b"\x1b%1:AB") != _dots(b":AB")
    assert _dots(BAR + b"\x1b%1AB") == _dots(b"AB")


def test_near_letter_quality_downloads_are_eighteen_rows():
    (dots,) = _dots(b"\x1bx1" + NLQ_BAR + b"\x1b%1:")
    assert len(dots) == 18
    assert len({x for x, _ in dots}) == 1


def test_each_quality_has_its_own_downloads():
    assert _dots(BAR + b"\x1b%1\x1bx1:A") == _dots(b"\x1bx1 A")


def test_initialising_keeps_the_downloads():
    assert _dots(BAR + b"\x1b@\x1b%1:") == _dots(BAR + b"\x1b%1:")


def test_a_range_beyond_the_six_codes_is_read_and_ignored():
    definition = b"\x1b&\x00AB" + b"\x80" + b"\xff" * 11 + b"\x80" + b"\xff" * 11
    assert _dots(definition + b"\x1b%1AB") == _dots(b"AB")


# -- Bit images -----------------------------------------------------------


def test_an_image_with_no_room_for_a_column_starts_the_next_line():
    full = b"\x1bK\xe0\x01" + b"\x80" * 480
    heights = {y for dots in _dots(full + b"\x1bK\x01\x00\x80") for _, y in dots}
    assert max(heights) - min(heights) == LINE


def test_backspace_after_an_image_returns_to_its_start():
    image = b"\x1bK\x3c\x00" + b"\x80" * 60
    assert _marks(b"AB" + image + b"\x08C")["C"] == (2, 0)
