"""Pin real drivers' output of the test page as test data, so tests need no drivers.

For each driver below, the bytes it sends and the raster it meant are
written, gzipped, to tests/drivers/data/, with a manifest recording each
raster's format and resolution and the versions of CUPS and Ghostscript
that made them. tests/drivers/ holds the models to them.

Run from the repository root after changing a driver below or the test page:

    uv run python tools/print-drivers/pin_regression_data.py
"""

from __future__ import annotations

import gzip
import json
import subprocess
import sys
from pathlib import Path

import click

sys.path.insert(0, str(Path(__file__).parent))
from drivers import CupsDriver, DriverError, GhostscriptDriver  # noqa: E402
from test_page import test_page_pdf  # noqa: E402

DRIVERS = (
    CupsDriver("drv:///sample.drv/epson9.ppd", "60x72dpi"),
    CupsDriver("drv:///sample.drv/epson9.ppd", "120x72dpi"),
    CupsDriver("drv:///sample.drv/epson9.ppd", "240x72dpi"),
    GhostscriptDriver("eps9high", "240x216"),
    GhostscriptDriver("ibmpro", "120x72"),
    GhostscriptDriver("ibmpro", "240x72"),
)


def _version(command: list[str]) -> str:
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()


@click.command()
@click.option(
    "--data-dirpath",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("tests/drivers/data"),
    show_default=True,
)
@click.option(
    "--work-dirpath",
    type=click.Path(file_okay=False, path_type=Path),
    default=Path("print-drivers-output/pinning"),
    show_default=True,
)
def main(data_dirpath: Path, work_dirpath: Path):
    """Pin real drivers' output of the test page as test data."""
    data_dirpath.mkdir(parents=True, exist_ok=True)
    work_dirpath.mkdir(parents=True, exist_ok=True)
    pdf_filepaths = {}
    for greys in (True, False):
        pdf_filepaths[greys] = work_dirpath / f"test-page{'' if greys else '-black'}.pdf"
        pdf_filepaths[greys].write_bytes(test_page_pdf(greys=greys))
    manifest = {
        "made_by": {
            "cups": _version(["cups-config", "--version"]),
            "ghostscript": _version(["gs", "--version"]),
        },
        "drivers": {},
    }
    for driver in DRIVERS:
        try:
            output = driver.run(pdf_filepaths[driver.raster_is_the_drivers_own], work_dirpath)
        except DriverError as error:
            raise click.ClickException(str(error)) from error
        stem = driver.name.replace(":", "-")
        raster_filename = f"{stem}.{output.raster_format}.gz"
        capture_filename = f"{stem}.prn.gz"
        (data_dirpath / capture_filename).write_bytes(gzip.compress(output.capture, mtime=0))
        (data_dirpath / raster_filename).write_bytes(gzip.compress(output.raster_data, mtime=0))
        manifest["drivers"][stem] = {
            "driver": driver.name,
            "capture": capture_filename,
            "raster": raster_filename,
            "resolution": list(output.resolution),
        }
        click.echo(f"{stem}: {len(output.capture)} bytes, {output.raster_format} raster")
    (data_dirpath / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    main()
