"""Computer-side printer drivers, run on a PDF to give a raster and the printer's bytes.

A driver here is something a real computer uses to print to a real
printer: a CUPS raster driver (a PPD and its filter), or one of
Ghostscript's printer devices. Each turns a PDF into the bytes it would
send to the printer, and into the raster it meant those bytes to print,
so that a model's page can be measured against the driver's intention.

CUPS's own programs are found with ``cups-config --serverbin``, so the
same code serves macOS and Linux, and a driver's PPD comes from
``cups-driverd`` given a ``drv:///`` URI, so no print queue is needed.
Ghostscript is AGPL and is only ever run as a separate program.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from papyrium.core.fidelity import RasterPage, read_cups_raster, read_pbm


class DriverError(Exception):
    """A driver could not be run."""


@dataclass(frozen=True)
class DriverOutput:
    """What a driver made of a PDF: the bytes it sent and the raster it meant.

    *raster_data* is the raster as the driver or Ghostscript wrote it, CUPS
    raster (``ras``) or binary PBM (``pbm``), at *resolution* in dots per inch.
    """

    capture: bytes
    raster_data: bytes
    raster_format: str
    resolution: tuple[int, int]

    @property
    def raster(self) -> list[RasterPage]:
        if self.raster_format == "ras":
            return read_cups_raster(self.raster_data)
        return read_pbm(self.raster_data, *self.resolution)


def _run(command: list[str], **kwargs) -> bytes:
    if shutil.which(command[0]) is None and not Path(command[0]).exists():
        raise DriverError(f"{command[0]} is not installed")
    result = subprocess.run(command, capture_output=True, **kwargs)
    if result.returncode != 0:
        raise DriverError(f"{command[0]} failed:\n{result.stderr.decode(errors='replace')}")
    return result.stdout


@cache
def cups_serverbin_dirpath() -> Path:
    """Where CUPS keeps its filters and daemons."""
    return Path(_run(["cups-config", "--serverbin"]).decode().strip())


@dataclass(frozen=True)
class CupsDriver:
    """A CUPS raster driver: a PPD, from a ``drv:///`` URI, a queue or a file, and its filter.

    *ppd* is a ``drv:///`` URI (``drv:///sample.drv/epson9.ppd``), the name of
    a queue whose PPD is in ``/etc/cups/ppd``, or a PPD file's path.
    """

    ppd: str
    resolution: str
    page_size: str = "Letter"

    #: The raster is the one the filter itself read, halftones and all.
    raster_is_the_drivers_own = True

    @property
    def name(self) -> str:
        stem = self.ppd.rsplit("/", 1)[-1].removesuffix(".ppd")
        return f"cups:{stem}:{self.resolution}:{self.page_size}"

    def ppd_text(self) -> str:
        if self.ppd.startswith("drv:"):
            daemon_filepath = cups_serverbin_dirpath() / "daemon" / "cups-driverd"
            return _run([str(daemon_filepath), "cat", self.ppd]).decode("latin-1")
        queue_filepath = Path("/etc/cups/ppd") / f"{self.ppd}.ppd"
        filepath = queue_filepath if queue_filepath.exists() else Path(self.ppd)
        if not filepath.exists():
            raise DriverError(f"no PPD from {self.ppd!r}: not a drv: URI, queue or file")
        return filepath.read_text(encoding="latin-1")

    def filter_filepath(self, ppd_text: str) -> Path:
        """The filter the PPD names for CUPS raster."""
        for line in ppd_text.splitlines():
            if line.startswith("*cupsFilter:") and "application/vnd.cups-raster" in line:
                return cups_serverbin_dirpath() / "filter" / line.split('"')[1].split()[-1]
        raise DriverError(f"the PPD from {self.ppd!r} names no filter for CUPS raster")

    def run(self, pdf_filepath: Path, work_dirpath: Path) -> DriverOutput:
        work_dirpath.mkdir(parents=True, exist_ok=True)
        ppd_text = self.ppd_text()
        ppd_filepath = work_dirpath / "driver.ppd"
        ppd_filepath.write_text(ppd_text, encoding="latin-1")
        options = ["-o", f"PageSize={self.page_size}", "-o", f"Resolution={self.resolution}"]
        # cupsfilter rasterises the PDF as a queue with this PPD would; the
        # driver's filter turns the raster into the printer's bytes.
        raster = _run(
            [
                "cupsfilter",
                "-p",
                str(ppd_filepath),
                "-m",
                "application/vnd.cups-raster",
                *options,
                str(pdf_filepath),
            ]
        )
        raster_filepath = work_dirpath / f"{self.name.replace(':', '-')}.ras"
        raster_filepath.write_bytes(raster)
        capture = _run(
            [
                str(self.filter_filepath(ppd_text)),
                "1",
                "papyrium",
                "test-page",
                "1",
                " ".join(options[1::2]),
                str(raster_filepath),
            ],
            env={**os.environ, "PPD": str(ppd_filepath)},
        )
        x_resolution, y_resolution = (
            int(n) for n in self.resolution.removesuffix("dpi").split("x")
        )
        return DriverOutput(capture, raster, "ras", (x_resolution, y_resolution))


@dataclass(frozen=True)
class GhostscriptDriver:
    """One of Ghostscript's printer devices, such as ``epson`` or ``ibmpro``.

    The raster is Ghostscript's own rendering of the page, as binary PBM, at
    the same resolution and on the same paper.
    """

    device: str
    resolution: str
    page_size: str = "letter"

    #: The raster is a separate rendering, whose halftones differ from the
    #: device's, so only black and white pages compare.
    raster_is_the_drivers_own = False

    @property
    def name(self) -> str:
        return f"gs:{self.device}:{self.resolution}:{self.page_size}"

    def run(self, pdf_filepath: Path, work_dirpath: Path) -> DriverOutput:
        x_resolution, y_resolution = (int(n) for n in self.resolution.split("x"))
        common = [
            "gs",
            "-q",
            "-dSAFER",
            "-dBATCH",
            "-dNOPAUSE",
            "-dFIXEDMEDIA",
            f"-sPAPERSIZE={self.page_size.lower()}",
            f"-r{self.resolution}",
            "-sOutputFile=-",
        ]
        capture = _run([*common, f"-sDEVICE={self.device}", str(pdf_filepath)])
        raster = _run([*common, "-sDEVICE=pbmraw", str(pdf_filepath)])
        return DriverOutput(capture, raster, "pbm", (x_resolution, y_resolution))


def parse_driver(text: str):
    """A driver from its name: ``cups:PPD:RESOLUTION[:PAGE]`` or ``gs:DEVICE:RESOLUTION[:PAGE]``.

    PPD is a ``drv:///`` URI's last part, from CUPS's sample drivers
    (``epson9``, ``okidata9``, ``epson24``), a queue's name or a PPD file.
    """
    kind, _, rest = text.partition(":")
    parts = rest.split(":")
    if kind == "cups" and len(parts) in (2, 3):
        ppd = parts[0]
        if "/" not in ppd and not (Path("/etc/cups/ppd") / f"{ppd}.ppd").exists():
            ppd = f"drv:///sample.drv/{ppd}.ppd"
        return CupsDriver(ppd, *parts[1:])
    if kind == "gs" and len(parts) in (2, 3):
        return GhostscriptDriver(*parts)
    raise DriverError(
        f"not a driver: {text!r}; give cups:PPD:RESOLUTION[:PAGE] or gs:DEVICE:RESOLUTION[:PAGE]"
    )
