# Pinned driver output

What real computer-side drivers made of Papyrium's own test page
(`tools/print-drivers/test_page.py`): for each driver its bytes
(`.prn.gz`) and the raster it meant them to print (`.ras.gz`, CUPS raster,
or `.pbm.gz`, binary PBM), with `manifest.json` naming each and the
versions that made them. Made by `tools/print-drivers/pin_regression_data.py`
with CUPS's sample Epson 9-pin driver (`rastertoepson`, Apache-2.0) and
Ghostscript's `eps9high` and `ibmpro` devices, the latter run as a separate
program. Remake them only when the drivers or the test page change; the
tests beside this directory hold the models to them.
