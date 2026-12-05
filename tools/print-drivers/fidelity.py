"""Measure how faithfully Papyrium's models print what real computer-side drivers send.

Each driver (drivers.py) turns the test page (test_page.py) into the bytes
it would send a printer and the raster it meant them to print. Each model
prints those bytes, and its first page's dots are compared with the
raster's black pixels at the raster's resolution. A model that obeys every
command the driver sends strikes one dot for each black pixel and no others,
a fidelity of 1. One whole offset is allowed, since where the paper sits
under the head is the operator's business.

A shortfall is a finding, not yet a bug: it may be the real printer's, as
when a driver sends a command the printer lacks, and the printer's
firmware, then its manual, decide which. --without-absolute-moves takes
ESC $ out of the bytes, so the rest of what a driver sends can be measured
on printers without it, and --diff-dirpath draws each comparison: missing
dots red, extra dots blue, matched black.

Run from the repository root:

    uv run python tools/print-drivers/fidelity.py
    uv run python tools/print-drivers/fidelity.py --driver cups:epson9:120x72dpi:A4 \\
        --model epson-fx80 -M stationery=sheet -M form-length=12
    uv run python tools/print-drivers/fidelity.py --driver gs:ibmpro:120x72 \\
        --model ibm-proprinter-ii --diff-dirpath fidelity-output/diffs
"""

from __future__ import annotations

import logging
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import click

sys.path.insert(0, str(Path(__file__).parent))
from drivers import DriverError, parse_driver  # noqa: E402
from raster import RasterPage  # noqa: E402
from test_page import test_page_pdf  # noqa: E402

from papyrium.cli.plugins import MODELS  # noqa: E402
from papyrium.core.page import UNITS_PER_INCH  # noqa: E402

#: Drivers measured when none is named: every resolution of CUPS's sample
#: Epson and Oki 9-pin drivers, on Letter.
DEFAULT_DRIVERS = tuple(
    f"cups:{ppd}:{resolution}:Letter"
    for ppd in ("epson9", "okidata9")
    for resolution in ("60x72dpi", "120x72dpi", "240x72dpi")
)


@dataclass(frozen=True)
class Comparison:
    """How a model's dots compare with a driver's raster.

    *beyond_line* counts the raster's pixels past the end of the printer's
    line, which no printer could print, and which are left out of the rest.
    """

    expected: frozenset[tuple[int, int]]
    printed: frozenset[tuple[int, int]]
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
        """Matched dots over all the dots expected or printed: 1 is exact."""
        return self.matched / max(len(self.expected | self.printed), 1)


def _best_shift(expected: Counter, printed: Counter, span: int) -> int:
    """The shift of *printed*'s profile that best lines it up with *expected*'s."""
    return max(
        range(-span, span + 1),
        key=lambda shift: sum(n * expected.get(i + shift, 0) for i, n in printed.items()),
    )


def compare(
    model_name: str,
    options: dict,
    capture: bytes,
    raster: RasterPage,
    *,
    line_inches: float = 8,
) -> Comparison:
    """Print *capture* with the model and compare its pages with *raster*.

    The pages are taken as one continuous strip of paper, so a raster that
    runs over a perforation is still compared whole. The printer's line,
    *line_inches* long, is centred across the paper, as every model has it,
    and the raster's pixels outside it are left out.
    """
    collector = _WarningCollector()
    papyrium_logger = logging.getLogger("papyrium")
    papyrium_logger.addHandler(collector)
    try:
        interpreter = MODELS.create(model_name, options).create_interpreter()
        pages = interpreter.feed(capture) + interpreter.finish()
    finally:
        papyrium_logger.removeHandler(collector)
    x_step = UNITS_PER_INCH // raster.x_resolution
    y_step = UNITS_PER_INCH // raster.y_resolution
    dots, sheet_top = set(), 0
    for page in pages:
        dots.update(
            (round(x / x_step), round((sheet_top + y) / y_step)) for x, y in page.all_dots()
        )
        sheet_top += page.height
    dx = _best_shift(
        Counter(x for x, _ in raster.pixels), Counter(x for x, _ in dots), raster.width // 2
    )
    dy = _best_shift(
        Counter(y for _, y in raster.pixels), Counter(y for _, y in dots), raster.height
    )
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


class _WarningCollector(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def without_absolute_moves(capture: bytes) -> bytes:
    """*capture* with each ESC $ before a bit image made a CR and blank columns.

    rastertoepson places a bit image with ESC $ n, n/60 inch from the left
    margin, followed at once by ESC * m. The same image started at the
    margin after a CR, with n/60 inch of empty columns in front, prints the
    same dots without ESC $, so a printer that lacks it can be measured on
    everything else the driver sends.
    """
    columns_per_sixtieth = {0: 1, 1: 2, 2: 2, 3: 4, 6: 3 / 2}
    out, i = bytearray(), 0
    while i < len(capture):
        mode = capture[i + 6] if i + 6 < len(capture) else None
        if (
            capture[i : i + 2] == b"\x1b$"
            and capture[i + 4 : i + 6] == b"\x1b*"
            and mode in columns_per_sixtieth
        ):
            sixtieths = capture[i + 2] | capture[i + 3] << 8
            count = capture[i + 7] | capture[i + 8] << 8
            blank = int(sixtieths * columns_per_sixtieth[mode])
            total = count + blank
            out += b"\r\x1b*" + bytes([mode, total & 255, total >> 8]) + bytes(blank)
            out += capture[i + 9 : i + 9 + count]
            i += 9 + count
        else:
            out.append(capture[i])
            i += 1
    return bytes(out)


def draw_difference(comparison: Comparison, raster: RasterPage, filepath: Path) -> None:
    """A PNG of the comparison: matched dots black, missing red, extra blue."""
    from PIL import Image

    image = Image.new("RGB", (raster.width, raster.height), "white")
    for colour, dots in (
        ((0, 0, 0), comparison.expected & comparison.printed),
        ((220, 0, 0), comparison.expected - comparison.printed),
        ((0, 80, 220), comparison.printed - comparison.expected),
    ):
        for x, y in dots:
            if 0 <= x < raster.width and 0 <= y < raster.height:
                image.putpixel((x, y), colour)
    image.save(filepath)


@click.command()
@click.option(
    "--driver",
    "driver_names",
    multiple=True,
    help="cups:PPD:RESOLUTION[:PAGE] or gs:DEVICE:RESOLUTION[:PAGE]; "
    "default: CUPS's Epson and Oki 9-pin drivers at each resolution.",
)
@click.option(
    "--model",
    "model_names",
    multiple=True,
    help="Models to measure; default: every installed model.",
)
@click.option("-M", "option_pairs", multiple=True, help="A model option, NAME=VALUE.")
@click.option(
    "--without-absolute-moves",
    is_flag=True,
    help="Replace the driver's ESC $ with blank columns, to measure the rest.",
)
@click.option(
    "--diff-dirpath",
    type=click.Path(file_okay=False, path_type=Path),
    help="Draw each comparison as a PNG here.",
)
@click.option(
    "--output-dirpath",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("print-drivers-output"),
    show_default=True,
    help="Where the PDF, rasters and captures go.",
)
def main(
    driver_names, model_names, option_pairs, without_absolute_moves, diff_dirpath, output_dirpath
):
    """Measure how faithfully each model prints what real drivers send."""
    options = dict(pair.split("=", 1) for pair in option_pairs)
    model_names = model_names or sorted(MODELS.names())
    output_dirpath.mkdir(parents=True, exist_ok=True)
    pdf_filepaths = {}
    for greys in (True, False):
        pdf_filepaths[greys] = output_dirpath / f"test-page{'' if greys else '-black'}.pdf"
        pdf_filepaths[greys].write_bytes(test_page_pdf(greys=greys))
    if diff_dirpath:
        diff_dirpath.mkdir(parents=True, exist_ok=True)
    click.echo(
        "driver\tmodel\tfidelity\texpected\tmissing\textra\tbeyond line\tpages\toffset\twarnings"
    )
    for driver_name in driver_names or DEFAULT_DRIVERS:
        try:
            driver = parse_driver(driver_name)
            pdf_filepath = pdf_filepaths[driver.raster_is_the_drivers_own]
            output = driver.run(pdf_filepath, output_dirpath)
        except DriverError as error:
            raise click.ClickException(str(error)) from error
        capture_filepath = output_dirpath / f"{driver.name.replace(':', '-')}.prn"
        capture_filepath.write_bytes(output.capture)
        capture = output.capture
        if without_absolute_moves:
            capture = without_absolute_moves(capture)
        raster = output.raster[0]
        for model_name in model_names:
            result = compare(model_name, options, capture, raster)
            warnings = Counter(message[:60] for message in result.warnings)
            click.echo(
                f"{driver.name}\t{model_name}\t{result.fidelity:.3f}\t{len(result.expected)}\t"
                f"{result.missing}\t{result.extra}\t{result.beyond_line}\t{result.page_count}\t"
                f"{result.offset}\t"
                f"{'; '.join(f'{n} x {m}' for m, n in warnings.items())}"
            )
            if diff_dirpath:
                stem = f"{driver.name.replace(':', '-')}-{model_name}"
                draw_difference(result, raster, diff_dirpath / f"{stem}.png")


if __name__ == "__main__":
    main()
