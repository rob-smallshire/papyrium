"""Measure how faithfully Papyrium's models print what real computer-side drivers send.

Each driver (drivers.py) turns the test page (test_page.py) into the bytes
it would send a printer and the raster it meant them to print. Each model
prints those bytes, and papyrium.core.fidelity compares its dots with the
raster's black pixels at the raster's resolution. A model that obeys every
command the driver sends strikes one dot for each black pixel and no others,
a fidelity of 1.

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

import sys
from collections import Counter
from pathlib import Path

import click

sys.path.insert(0, str(Path(__file__).parent))
from drivers import DriverError, parse_driver  # noqa: E402
from test_page import test_page_pdf  # noqa: E402

from papyrium.cli.plugins import MODELS  # noqa: E402
from papyrium.core.fidelity import compare, draw_difference  # noqa: E402
from papyrium.language.escp.writing import absolute_moves_as_blank_columns  # noqa: E402

#: Drivers measured when none is named: every resolution of CUPS's sample
#: Epson and Oki 9-pin drivers, on Letter.
DEFAULT_DRIVERS = tuple(
    f"cups:{ppd}:{resolution}:Letter"
    for ppd in ("epson9", "okidata9")
    for resolution in ("60x72dpi", "120x72dpi", "240x72dpi")
)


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
            capture = absolute_moves_as_blank_columns(capture)
        raster = output.raster[0]
        for model_name in model_names:
            result = compare(MODELS.create(model_name, options), capture, raster)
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
