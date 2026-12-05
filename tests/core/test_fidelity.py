"""Measuring a model's pages against the raster a driver meant to print."""

from __future__ import annotations

import struct

import pytest

from papyrium.cli.plugins import MODELS
from papyrium.core.fidelity import RasterPage, compare, read_cups_raster, read_pbm
from papyrium.language.escp.writing import FF, picture


def _raster(width: int, height: int, ink, *, x_resolution=120, y_resolution=72) -> RasterPage:
    pixels = frozenset((x, y) for y in range(height) for x in range(width) if ink(x, y))
    return RasterPage(x_resolution, y_resolution, width, height, pixels)


def _diagonal(x: int, y: int) -> bool:
    return x // 3 == y or x == 0


def _fx80():
    return MODELS.create("epson-fx80", {"stationery": "sheet"})


# --- Reading rasters ---


def test_read_pbm_gives_the_black_pixels():
    data = b"P4\n# a comment\n10 2\n" + bytes([0b10000000, 0b01000000, 0, 0b11000000])
    (page,) = read_pbm(data, 120, 72)
    assert (page.width, page.height) == (10, 2)
    assert page.pixels == {(0, 0), (9, 0), (8, 1), (9, 1)}
    assert (page.x_resolution, page.y_resolution) == (120, 72)


def _cups_header(width: int, height: int, bytes_per_line: int) -> bytes:
    header = bytearray(1796)
    struct.pack_into(">II", header, 276, 60, 72)
    struct.pack_into(">II", header, 372, width, height)
    struct.pack_into(">II", header, 388, 1, bytes_per_line)
    return bytes(header)


def test_read_cups_raster_version_3_uncompressed():
    data = b"RaS3" + _cups_header(9, 2, 2) + bytes([0x81, 0x80, 0x00, 0x00])
    (page,) = read_cups_raster(data)
    assert page.pixels == {(0, 0), (7, 0), (8, 0)}
    assert (page.x_resolution, page.y_resolution) == (60, 72)


def test_read_cups_raster_version_2_compressed():
    # Row 0, used twice: 0xF0 once, then 0x00 twice; row 2: two bytes
    # copied literally, then the rest of the line cleared.
    rows = bytes([1, 0, 0xF0, 1, 0x00]) + bytes([0, 255, 0x00, 0x00, 128])
    data = b"RaS2" + _cups_header(24, 3, 3) + rows
    (page,) = read_cups_raster(data)
    assert page.pixels == {(x, y) for x in range(4) for y in (0, 1)}


def test_read_cups_raster_refuses_other_streams():
    with pytest.raises(ValueError):
        read_cups_raster(b"%PDF-1.4")


# --- Comparing ---


def test_a_model_obeying_every_command_scores_one():
    capture = picture(60, 16, _diagonal) + FF
    comparison = compare(_fx80(), capture, _raster(60, 16, _diagonal))
    assert (comparison.missing, comparison.extra) == (0, 0)
    assert comparison.fidelity == 1


def test_missing_and_extra_dots_are_counted():
    capture = picture(60, 16, _diagonal) + FF
    comparison = compare(_fx80(), capture, _raster(61, 16, lambda x, y: _diagonal(x, y) or x == 60))
    assert comparison.missing == 16
    assert comparison.extra == 0
    assert comparison.fidelity < 1


def test_one_offset_is_allowed_for_where_the_paper_sits():
    capture = picture(60, 16, _diagonal) + FF
    shifted = _raster(80, 30, lambda x, y: x >= 20 and y >= 14 and _diagonal(x - 20, y - 14))
    comparison = compare(_fx80(), capture, shifted)
    assert (comparison.missing, comparison.extra) == (0, 0)


def test_pixels_past_the_line_are_counted_apart():
    # An 8-inch line at 60 dpi is 480 columns; the raster is a little wider.
    capture = picture(480, 8, lambda x, y: x % 7 == 0, mode=0) + FF
    raster = _raster(500, 8, lambda x, y: x % 7 == 0, x_resolution=60)
    comparison = compare(_fx80(), capture, raster)
    assert comparison.beyond_line == len([x for x in range(480, 500) if x % 7 == 0]) * 8
    assert (comparison.missing, comparison.extra) == (0, 0)


def test_a_job_over_a_perforation_is_compared_whole():
    # 11 inches of sheet, from 19/36 inch down: 840 rows reach the next sheet.
    capture = picture(30, 840, lambda x, y: x == y % 30) + FF
    comparison = compare(_fx80(), capture, _raster(30, 840, lambda x, y: x == y % 30))
    assert comparison.page_count == 2
    assert (comparison.missing, comparison.extra) == (0, 0)
