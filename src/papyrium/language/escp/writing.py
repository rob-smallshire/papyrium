"""Writing ESC/P jobs in code, for printers' demonstration pages and tests."""

from __future__ import annotations

from collections.abc import Callable

ESC = b"\x1b"
CR_LF = b"\r\n"
FF = b"\x0c"


def line(*parts: bytes | str) -> bytes:
    """*parts*, text in ASCII or bytes as they are, then CR LF."""
    return (
        b"".join(part.encode("ascii") if isinstance(part, str) else part for part in parts) + CR_LF
    )


def picture(
    width: int,
    rows: int,
    ink: Callable[[int, int], bool],
    *,
    mode: int = 1,
    command: bytes | None = None,
) -> bytes:
    """A picture *width* columns by *rows* dots, as bands of eight pins.

    *ink* says whether the dot at (column, row) is inked, row 0 the top.
    Each band is printed in the ``ESC *`` bit-image mode *mode*, or with
    the bit-image *command*, such as ``b"L"``, where one is given, and the
    paper fed 8/72 inch between bands, so they meet; the line spacing is
    then 1/6 inch again.
    """
    out = bytearray(ESC + b"3\x18")
    for top in range(0, rows, 8):
        columns = bytes(
            sum(0x80 >> pin for pin in range(8) if top + pin < rows and ink(x, top + pin))
            for x in range(width)
        )
        graphics = ESC + (command if command is not None else b"*" + bytes([mode]))
        out += graphics + bytes([width % 256, width // 256]) + columns + CR_LF
    return bytes(out + ESC + b"2")


#: Bit-image columns in 1/60 inch, for the ESC * densities whose columns fit it.
_COLUMNS_PER_SIXTIETH = {0: 1, 1: 2, 2: 2, 3: 4}


def absolute_moves_as_blank_columns(capture: bytes) -> bytes:
    """*capture* with each ESC $ that places a bit image made a CR and blank columns.

    A driver such as CUPS's ``rastertoepson`` places a bit image with
    ``ESC $`` n, n/60 inch from the left margin, followed at once by
    ``ESC *``. The same image started at the margin after a CR, with n/60
    inch of empty columns in front, prints the same dots without ``ESC $``,
    so a printer that lacks the command can be measured on everything else
    such a driver sends. Other bytes are left as they are.
    """
    out, i = bytearray(), 0
    while i < len(capture):
        mode = capture[i + 6] if i + 6 < len(capture) else None
        if (
            capture[i : i + 2] == ESC + b"$"
            and capture[i + 4 : i + 6] == ESC + b"*"
            and mode in _COLUMNS_PER_SIXTIETH
            and i + 9 <= len(capture)
        ):
            sixtieths = capture[i + 2] | capture[i + 3] << 8
            count = capture[i + 7] | capture[i + 8] << 8
            blank = sixtieths * _COLUMNS_PER_SIXTIETH[mode]
            total = count + blank
            out += b"\r" + ESC + b"*" + bytes([mode, total % 256, total // 256]) + bytes(blank)
            out += capture[i + 9 : i + 9 + count]
            i += 9 + count
        else:
            out.append(capture[i])
            i += 1
    return bytes(out)
