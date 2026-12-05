"""The models against what real computer-side drivers send, pinned from the drivers.

tools/print-drivers/pin_regression_data.py made data/ from the test page:
each driver's bytes and the raster it meant them to print, from CUPS's
Epson 9-pin driver and Ghostscript's eps9high and ibmpro devices. A model
that obeys every command a driver sends prints the raster exactly; one
that lacks a command garbles it as the real printer would, which its
firmware or manual confirms (tools/print-drivers/README.md).
"""

from __future__ import annotations

import gzip
import json
from functools import cache
from pathlib import Path

import pytest

from papyrium.cli.plugins import MODELS
from papyrium.core.fidelity import Comparison, RasterPage, compare, read_cups_raster, read_pbm
from papyrium.language.escp.writing import absolute_moves_as_blank_columns

DATA_DIRPATH = Path(__file__).parent / "data"

CUPS_EPSON_9_PIN = (
    "cups-epson9-60x72dpi-Letter",
    "cups-epson9-120x72dpi-Letter",
    "cups-epson9-240x72dpi-Letter",
)

#: ESC/P printers without ESC $: the LX-800's and KX-P1080U's firmware
#: lacks it, and the FX-80's and GLP II's manuals.
WITHOUT_ABSOLUTE_MOVES = ("epson-fx80", "epson-lx800", "panasonic-kx-p1080u", "centronics-glp-ii")

ESCP = (*WITHOUT_ABSOLUTE_MOVES, "star-lc10")


@cache
def _driver_output(stem: str) -> tuple[bytes, RasterPage]:
    entry = json.loads((DATA_DIRPATH / "manifest.json").read_text())["drivers"][stem]
    capture = gzip.decompress((DATA_DIRPATH / entry["capture"]).read_bytes())
    raster_data = gzip.decompress((DATA_DIRPATH / entry["raster"]).read_bytes())
    if entry["raster"].endswith(".ras.gz"):
        (raster, *_) = read_cups_raster(raster_data)
    else:
        (raster, *_) = read_pbm(raster_data, *entry["resolution"])
    return capture, raster


def _compare(model_name: str, stem: str, *, rewrite_absolute_moves: bool = False) -> Comparison:
    capture, raster = _driver_output(stem)
    if rewrite_absolute_moves:
        capture = absolute_moves_as_blank_columns(capture)
    return compare(MODELS.create(model_name, {"stationery": "sheet"}), capture, raster)


def _lost_last_band(stem: str, comparison: Comparison) -> frozenset[tuple[int, int]]:
    """The pixels of a page's last band when it has fewer than eight rows.

    rastertoepson copies a band out only when its eighth row arrives, so a
    page ending part way through a band never prints its last rows
    (https://github.com/OpenPrinting/cups/issues/1843).
    """
    _, raster = _driver_output(stem)
    last_full_row = raster.height // 8 * 8
    return frozenset((x, y) for x, y in comparison.expected if y >= last_full_row)


def _assert_exact(comparison: Comparison, *, except_missing=frozenset()) -> None:
    missing = comparison.expected - comparison.printed
    assert missing == except_missing
    assert comparison.extra == 0
    assert comparison.warnings == ()


# --- CUPS's Epson 9-pin driver ---


@pytest.mark.parametrize("stem", CUPS_EPSON_9_PIN)
def test_the_lc10_prints_the_cups_epson_driver_exactly(stem):
    comparison = _compare("star-lc10", stem)
    _assert_exact(comparison, except_missing=_lost_last_band(stem, comparison))


@pytest.mark.parametrize("model_name", WITHOUT_ABSOLUTE_MOVES)
@pytest.mark.parametrize("stem", CUPS_EPSON_9_PIN)
def test_printers_without_esc_dollar_obey_everything_else_the_cups_driver_sends(stem, model_name):
    comparison = _compare(model_name, stem, rewrite_absolute_moves=True)
    _assert_exact(comparison, except_missing=_lost_last_band(stem, comparison))


@pytest.mark.parametrize("model_name", WITHOUT_ABSOLUTE_MOVES)
def test_printers_without_esc_dollar_garble_the_cups_driver_as_the_real_ones_do(model_name):
    # Each band is placed with ESC $. Ignored, a band's first image prints at
    # the left margin, where the line feed before it left the head, and its
    # second runs on from the first instead of filling in its odd columns.
    assert _compare(model_name, "cups-epson9-120x72dpi-Letter").fidelity < 0.5


# --- Ghostscript's devices ---


@pytest.mark.parametrize("model_name", ESCP)
def test_escp_printers_print_ghostscripts_eps9high_exactly(model_name):
    _assert_exact(_compare(model_name, "gs-eps9high-240x216-letter"))


@pytest.mark.parametrize("model_name", (*ESCP, "ibm-proprinter-ii"))
def test_escp_printers_and_the_proprinter_print_ghostscripts_ibmpro_exactly(model_name):
    _assert_exact(_compare(model_name, "gs-ibmpro-120x72-letter"))


@pytest.mark.parametrize("model_name", ESCP)
def test_escp_printers_print_ghostscripts_ibmpro_at_240_dpi_exactly(model_name):
    _assert_exact(_compare(model_name, "gs-ibmpro-240x72-letter"))


def test_the_proprinter_ii_garbles_ghostscripts_ibmpro_at_240_dpi():
    # At 240 dpi the device sends ESC *, which IBM's technical reference
    # lists as not on the Proprinter II (p. 3-10).
    assert _compare("ibm-proprinter-ii", "gs-ibmpro-240x72-letter").fidelity < 0.1
