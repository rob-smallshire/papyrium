"""Writing ESC/P jobs in code: text lines and bit-image pictures."""

from helpers import LEFT, dots

from papyrium.language.escp.writing import ESC, absolute_moves_as_blank_columns, line, picture


def test_a_line_is_text_and_bytes_then_cr_lf():
    assert line("A", b"\x1bE", "B") == b"A\x1bEB\r\n"


def test_a_picture_prints_its_inked_dots_in_bands_that_meet():
    # A diagonal 3 columns wide and 12 rows deep: two bands of eight pins.
    printed = dots(picture(3, 12, lambda x, y: y == 4 * x, mode=0))
    # Mode 0 is 60 dots an inch (72 units); rows are 1/72 inch (60 units).
    assert sorted(printed) == [(LEFT, 0), (LEFT + 72, 240), (LEFT + 144, 480)]


def test_the_bands_join_without_a_gap():
    printed = dots(picture(1, 16, lambda x, y: True, mode=0))
    assert sorted(y for _, y in printed) == [row * 60 for row in range(16)]


def test_absolute_moves_become_blank_columns_after_a_carriage_return():
    # ESC $ 3 0 (3/60 inch), then ESC * 1 (120 dpi) with two columns.
    capture = b"A" + ESC + b"$\x03\x00" + ESC + b"*\x01\x02\x00\x81\x42" + b"\n"
    assert absolute_moves_as_blank_columns(capture) == (
        b"A\r" + ESC + b"*\x01\x08\x00" + bytes(6) + b"\x81\x42" + b"\n"
    )


def test_absolute_moves_not_before_a_bit_image_are_left_alone():
    capture = ESC + b"$\x03\x00X" + ESC + b"*\x09\x01\x00\xff"
    assert absolute_moves_as_blank_columns(capture) == capture
