"""Print a test page through a CUPS printer driver to Papyrium.

The test page (test_page.py) goes through a CUPS raster driver, and the
bytes the driver makes are printed by a Papyrium model, so what the driver
sends, and how the model prints it, can be seen together.

By default the page goes through the driver with cupsfilter, which needs
no queue and no running printer and makes the same bytes every time; the
raster, the capture and the pages are written to the output directory.
With --queue it is printed with lp to a CUPS queue, which sends it on to a
running `papyrium serve`, and the job appears among that printer's jobs.

Run from the repository root:

    uv run python tools/print-drivers/print_through_cups.py
    uv run python tools/print-drivers/print_through_cups.py --resolution 240x72dpi
    uv run python tools/print-drivers/print_through_cups.py --model epson-lx800
    uv run python tools/print-drivers/print_through_cups.py --queue LC10
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import click

sys.path.insert(0, str(Path(__file__).parent))
from drivers import CupsDriver, DriverError, parse_driver  # noqa: E402
from test_page import test_page_pdf  # noqa: E402


@click.command()
@click.option(
    "--ppd",
    default="epson9",
    show_default=True,
    help="The driver: one of CUPS's sample drivers (epson9, okidata9, epson24), "
    "a queue's name or a PPD file.",
)
@click.option(
    "--resolution",
    default="120x72dpi",
    show_default=True,
    help="The driver's resolution, such as 60x72dpi, 120x72dpi or 240x72dpi.",
)
@click.option("--page-size", default="Letter", show_default=True, help="The driver's page size.")
@click.option(
    "--queue",
    "queue_name",
    help="Print with lp to this CUPS queue, and on to a running papyrium serve.",
)
@click.option(
    "--model",
    default="star-lc10",
    show_default=True,
    help="The Papyrium printer model to print the capture.",
)
@click.option(
    "--output-dirpath",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("print-drivers-output"),
    show_default=True,
    help="Where the PDF, raster, capture and pages go (not with --queue).",
)
def main(ppd, resolution, page_size, queue_name, model, output_dirpath):
    """Print a test page through a CUPS printer driver to Papyrium."""
    output_dirpath.mkdir(parents=True, exist_ok=True)
    pdf_filepath = output_dirpath / "test-page.pdf"
    pdf_filepath.write_bytes(test_page_pdf())

    if queue_name:
        options = ["-o", f"PageSize={page_size}", "-o", f"Resolution={resolution}"]
        subprocess.run(["lp", "-d", queue_name, *options, str(pdf_filepath)], check=True)
        click.echo(
            f"Sent {pdf_filepath} to {queue_name}; the job appears among papyrium serve's jobs."
        )
        return

    try:
        driver = parse_driver(f"cups:{ppd}:{resolution}:{page_size}")
        assert isinstance(driver, CupsDriver)
        output = driver.run(pdf_filepath, output_dirpath)
    except DriverError as error:
        raise click.ClickException(str(error)) from error
    capture_filepath = output_dirpath / f"{driver.name.replace(':', '-')}.prn"
    capture_filepath.write_bytes(output.capture)
    click.echo(f"The driver made {len(output.capture)} bytes: {capture_filepath}")
    pages_dirpath = output_dirpath / model
    subprocess.run(
        [
            "papyrium",
            "render",
            str(capture_filepath),
            "--model",
            model,
            "-M",
            "stationery=sheet",
            "--output-dir",
            str(pages_dirpath),
        ],
        check=True,
    )
    click.echo(f"Pages: {pages_dirpath}")


if __name__ == "__main__":
    main()
