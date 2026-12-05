"""One-bit raster pages, read from CUPS raster streams and binary PBM files.

A raster is what a driver meant to print: one bit a pixel, set for black,
at the driver's resolution. Comparing it with the dots a model strikes from
the driver's bytes measures how faithfully the model obeys the driver.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

_CUPS_HEADER_SIZE = 1796


@dataclass(frozen=True)
class RasterPage:
    """A one-bit black raster page: its resolution, its size and its black pixels."""

    x_resolution: int
    y_resolution: int
    width: int
    height: int
    pixels: frozenset[tuple[int, int]]


def _pixels(rows: list[bytes], width: int) -> frozenset[tuple[int, int]]:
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

        def field(position: int) -> int:
            return struct.unpack_from(order + "I", header, position)[0]

        x_resolution, y_resolution = field(276), field(280)
        width, height = field(372), field(376)
        bits_per_pixel, bytes_per_line = field(388), field(392)
        if bits_per_pixel != 1:
            raise ValueError(f"expected one bit a pixel, not {bits_per_pixel}")
        rows: list[bytes] = []
        if compressed:
            # Each line: a repeat count, then runs; a run byte n below 128
            # repeats the next byte n + 1 times, above 128 copies 257 - n
            # bytes, and 128 clears the rest of the line.
            while len(rows) < height:
                repeat = data[offset] + 1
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
                rows.extend([bytes(line)] * repeat)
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
        offset += 1  # the single whitespace byte before the pixels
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
