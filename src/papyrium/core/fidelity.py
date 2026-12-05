"""Measuring a model's pages against the raster a driver meant them to print.

A computer-side driver, such as a CUPS raster driver or one of
Ghostscript's printer devices, turns a page into bytes for a printer from a
raster: one bit a pixel, set for black, at the driver's resolution. A model
that obeys every command the driver sends strikes one dot for each black
pixel and no others. :func:`compare` prints a capture with a model and
counts the dots matched, missing and extra, so a model can be measured,
and held, against the drivers its printer's users had.

The pages of a job are taken as one strip of paper, so a raster that runs
over a perforation is compared whole. One whole offset is allowed in each
direction, since where the paper sits under the head is the operator's
business. The printer's line, eight inches unless given, is centred across
the paper, as every model has it, and pixels outside it, which no printer
could print, are counted apart.
"""

from __future__ import annotations

import logging
import struct
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from papyrium.core.model import PrinterModel
from papyrium.core.page import UNITS_PER_INCH

_CUPS_HEADER_SIZE = 1796

Pixel = tuple[int, int]


@dataclass(frozen=True)
class RasterPage:
    """A one-bit raster page: its resolution in dots per inch, its size and its black pixels."""

    x_resolution: int
    y_resolution: int
    width: int
    height: int
    pixels: frozenset[Pixel]


def _pixels(rows: list[bytes], width: int) -> frozenset[Pixel]:
    return frozenset(
        (column, row_number)
        for row_number, row in enumerate(rows)
        if any(row)
        for column in range(width)
        if row[column >> 3] & (0x80 >> (column & 7))
    )


def read_cups_raster(data: bytes) -> list[RasterPage]:
    """The pages of a CUPS raster stream, versions 2 and 3, one bit a pixel.

    Raises:
        ValueError: The stream is not one this reads.
    """
    sync = data[:4]
    if sync in (b"RaS2", b"RaS3"):
        order = ">"
    elif sync in (b"2SaR", b"3SaR"):
        order = "<"
    else:
        raise ValueError(f"not a CUPS raster stream this reads: {sync!r}")
    compressed = sync in (b"RaS2", b"2SaR")
    pages, offset = [], 4
    while offset < len(data):
        header = data[offset : offset + _CUPS_HEADER_SIZE]
        offset += _CUPS_HEADER_SIZE

        def field(position: int, header: bytes = header) -> int:
            return struct.unpack_from(order + "I", header, position)[0]

        x_resolution, y_resolution = field(276), field(280)
        width, height = field(372), field(376)
        bits_per_pixel, bytes_per_line = field(388), field(392)
        if bits_per_pixel != 1:
            raise ValueError(f"expected one bit a pixel, not {bits_per_pixel}")
        rows: list[bytes] = []
        if compressed:
            # Each line: how many times it is used, less one, then runs. A run
            # byte n below 128 repeats the next byte n + 1 times, above 128
            # copies the next 257 - n bytes, and 128 clears the rest of the line.
            while len(rows) < height:
                uses = data[offset] + 1
                offset += 1
                line = bytearray()
                while len(line) < bytes_per_line:
                    count = data[offset]
                    offset += 1
                    if count == 128:
                        line.extend(bytes(bytes_per_line - len(line)))
                    elif count < 128:
                        line.extend(data[offset : offset + 1] * (count + 1))
                        offset += 1
                    else:
                        line.extend(data[offset : offset + 257 - count])
                        offset += 257 - count
                rows.extend([bytes(line)] * uses)
        else:
            for _ in range(height):
                rows.append(data[offset : offset + bytes_per_line])
                offset += bytes_per_line
        pages.append(
            RasterPage(x_resolution, y_resolution, width, height, _pixels(rows[:height], width))
        )
    return pages


def read_pbm(data: bytes, x_resolution: int, y_resolution: int) -> list[RasterPage]:
    """The pages of a binary (P4) PBM stream, which records no resolution of its own.

    Raises:
        ValueError: The stream is not binary PBM.
    """
    pages, offset = [], 0
    while offset < len(data):
        fields: list[bytes] = []
        while len(fields) < 3:
            while data[offset : offset + 1].isspace():
                offset += 1
            if data[offset : offset + 1] == b"#":
                offset = data.index(b"\n", offset) + 1
                continue
            end = offset
            while end < len(data) and not data[end : end + 1].isspace():
                end += 1
            fields.append(data[offset:end])
            offset = end
        offset += 1  # the one whitespace byte before the pixels
        if fields[0] != b"P4":
            raise ValueError(f"not binary PBM: {fields[0]!r}")
        width, height = int(fields[1]), int(fields[2])
        bytes_per_line = (width + 7) // 8
        rows = [
            data[offset + row * bytes_per_line : offset + (row + 1) * bytes_per_line]
            for row in range(height)
        ]
        offset += height * bytes_per_line
        pages.append(RasterPage(x_resolution, y_resolution, width, height, _pixels(rows, width)))
    return pages


@dataclass(frozen=True)
class Comparison:
    """How a model's dots compare with a raster, in the raster's pixels.

    *expected* are the raster's black pixels within the printer's line and
    *printed* the dots struck, moved by *offset*; *beyond_line* counts the
    pixels outside the line, left out of the rest.
    """

    expected: frozenset[Pixel]
    printed: frozenset[Pixel]
    beyond_line: int
    offset: tuple[int, int]
    page_count: int
    warnings: tuple[str, ...]

    @property
    def matched(self) -> int:
        return len(self.expected & self.printed)

    @property
    def missing(self) -> int:
        return len(self.expected - self.printed)

    @property
    def extra(self) -> int:
        return len(self.printed - self.expected)

    @property
    def fidelity(self) -> float:
        """Dots matched over the dots expected or printed: 1 is exact."""
        return self.matched / max(len(self.expected | self.printed), 1)


def _candidate_shifts(expected: list[int], printed: list[int]) -> set[int]:
    """Likely shifts along one axis: those lining up the two sides' ends, busiest and middle.

    A page printed right lines up on all of them; one with dots lost or
    added at an edge still lines up on the others.
    """
    if not expected or not printed:
        return {0}
    expected_profile, printed_profile = Counter(expected), Counter(printed)
    return {
        min(expected) - min(printed),
        max(expected) - max(printed),
        expected_profile.most_common(1)[0][0] - printed_profile.most_common(1)[0][0],
        round(sum(expected) / len(expected) - sum(printed) / len(printed)),
    }


def _best_offset(expected: frozenset[Pixel], dots: set[Pixel]) -> Pixel:
    """The candidate offset of *dots* that lines up the most of a sample of them with *expected*."""
    sample = sorted(dots)[:: max(1, len(dots) // 4000)]
    dxs = _candidate_shifts([x for x, _ in expected], [x for x, _ in dots])
    dys = _candidate_shifts([y for _, y in expected], [y for _, y in dots])
    return max(
        sorted((dx, dy) for dx in dxs for dy in dys),
        key=lambda offset: sum((x + offset[0], y + offset[1]) in expected for x, y in sample),
    )


class _WarningCollector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def compare(
    model: PrinterModel, capture: bytes, raster: RasterPage, *, line_inches: float = 8
) -> Comparison:
    """Print *capture* with *model* and compare its pages with *raster*.

    The warnings the model logs while printing are kept with the result.
    """
    collector = _WarningCollector()
    papyrium_logger = logging.getLogger("papyrium")
    papyrium_logger.addHandler(collector)
    try:
        interpreter = model.create_interpreter()
        pages = interpreter.feed(capture) + interpreter.finish()
    finally:
        papyrium_logger.removeHandler(collector)
    x_step = UNITS_PER_INCH // raster.x_resolution
    y_step = UNITS_PER_INCH // raster.y_resolution
    dots: set[Pixel] = set()
    sheet_top = 0
    for page in pages:
        dots.update(
            (round(x / x_step), round((sheet_top + y) / y_step)) for x, y in page.all_dots()
        )
        sheet_top += page.height
    dx, dy = _best_offset(raster.pixels, dots)
    line_units = round(line_inches * UNITS_PER_INCH)
    paper_width = pages[0].width if pages else line_units
    line_start = round((paper_width - line_units) / 2 / x_step) + dx
    line_end = line_start + round(line_inches * raster.x_resolution)
    expected = frozenset((x, y) for x, y in raster.pixels if line_start <= x < line_end)
    return Comparison(
        expected=expected,
        printed=frozenset((x + dx, y + dy) for x, y in dots),
        beyond_line=len(raster.pixels) - len(expected),
        offset=(dx, dy),
        page_count=len(pages),
        warnings=tuple(collector.messages),
    )


def draw_difference(comparison: Comparison, raster: RasterPage, filepath: Path) -> None:
    """Draw *comparison* as a PNG at the raster's size: matched black, missing red, extra blue."""
    from PIL import Image

    image = Image.new("RGB", (raster.width, raster.height), "white")
    for colour, pixels in (
        ((0, 0, 0), comparison.expected & comparison.printed),
        ((220, 0, 0), comparison.expected - comparison.printed),
        ((0, 80, 220), comparison.printed - comparison.expected),
    ):
        for x, y in pixels:
            if 0 <= x < raster.width and 0 <= y < raster.height:
                image.putpixel((x, y), colour)
    image.save(filepath)
