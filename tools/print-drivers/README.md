# Printing through real computer-side drivers

What a modern computer sends to an old printer comes from a driver, and a
driver's assumptions about the printer are a test of Papyrium's model of
it. These tools run real drivers on a test page and measure how faithfully
each model prints what they send.

- `test_page.py` makes the test page, a US Letter PDF: a one-inch grid, a
  border half an inch in, diagonals, text from 6 to 48 points and grey
  squares, or the same in black only.
- `drivers.py` runs a driver on it, giving the bytes the driver sends and
  the raster it meant them to print: a **CUPS raster driver** (a PPD and its
  filter, such as CUPS's own `rastertoepson`), or a **Ghostscript printer
  device** (such as `epson` or `ibmpro`).
- `fidelity.py` prints each driver's bytes with each model and compares the
  dots with the raster at the raster's resolution, with
  `papyrium.core.fidelity`. A model that obeys every command strikes one
  dot for each black pixel and no others: a fidelity of 1.
- `pin_regression_data.py` pins some drivers' output in
  `tests/drivers/data/`, where `tests/drivers/` holds the models to it
  without needing the drivers, CUPS's bug of the lost last band allowed.
- `print_through_cups.py` prints the test page through one CUPS driver
  with one model, to look at the pages.

```sh
uv run python tools/print-drivers/fidelity.py                     # CUPS's Epson and Oki 9-pin drivers, every model
uv run python tools/print-drivers/fidelity.py --driver cups:epson9:120x72dpi:A4 \
    --model epson-fx80 -M stationery=sheet -M form-length=12
uv run python tools/print-drivers/fidelity.py --driver gs:eps9high:240x216 \
    --diff-dirpath print-drivers-output/diffs                     # missing dots red, extra blue
uv run python tools/print-drivers/print_through_cups.py --model epson-lx800
```

They need CUPS (macOS has it; on Linux the `cups` and `cups-filters`
packages), and Ghostscript for its devices. No print queue is needed: a
CUPS driver's PPD comes from `cups-driverd` given its `drv:///` URI, and
CUPS's programs are found with `cups-config --serverbin`. A driver is named
`cups:PPD:RESOLUTION[:PAGE]`, PPD being one of CUPS's sample drivers
(`epson9`, `okidata9`, `epson24`), a queue or a PPD file, or
`gs:DEVICE:RESOLUTION[:PAGE]`. Ghostscript is AGPL, so it is only ever run
as a separate program, and its source is not read.

## Reading a shortfall

A fidelity below 1 is a finding, not yet a bug. The driver may send a
command the real printer lacks, and then the real printer garbles the page
too. The printer's firmware decides, where it has been read, and its manual
where not; the model is wrong only where it differs from them.

- **The page and the line.** These printers have an 8-inch line, centred
  on the paper in every model. Pixels outside it are counted as *beyond
  line* and left out of the score; a driver that draws on all 8½ inches of
  a sheet loses them on the real printer too.
- **Sheets.** A job's sheets are compared as one strip of paper, so an
  image that runs over a perforation is compared whole. The paper is as
  long as the model's `form-length`, 11 or 12 inches; there is no A4 sheet,
  so A4 pages need `-M form-length=12`.
- **One offset** is allowed in each direction, since where the paper sits
  under the head is the operator's business.
- **`--without-absolute-moves`** replaces each `ESC $` with a CR and blank
  columns, the same picture without the command, to measure everything
  else a driver sends on printers that lack it.

## CUPS's Epson 9-pin driver

`drv:///sample.drv/epson9.ppd`, filter `rastertoepson` (CUPS 2.3; the
filter's 9-pin path has changed since only in validating its input). At
60x72, 120x72 and 240x72 dpi, on Letter, Legal, A4 or US fanfold, it sends,
once a page:

| Bytes | What for |
|---|---|
| `ESC @` | Reset |
| `ESC P`, DC2 | Pica, not condensed |
| `ESC x 0`, `ESC U 0` | Draft, bidirectional; `ESC x 1`, `ESC U 1` at 240 dpi |
| `ESC l 0`, `ESC Q` n | Margins, n the page width in pica columns (85 for Letter) |
| `ESC 2`, `ESC C` n | Page length in sixths of an inch (66 for Letter) |
| `ESC N 0`, `ESC O` | No skip over the perforation |
| `ESC 3 24` | 24/216 inch line spacing, eight pin rows |

and for each band of eight raster rows, `CR`, or `ESC $` n to the first
1/60 inch with ink, then `ESC *` m with the band as an image (m = 0, 1 or
3 at 60, 120 and 240 dpi), and LF. At 120 and 240 dpi each band is sent
twice, its even columns then its odd, placed again by CR or `ESC $`, as a
9-pin head cannot fire a pin in two adjacent columns. FF ends the page and
`ESC @` the job.

So everything rests on `ESC $` (absolute horizontal position, 1/60 inch).
The rasterised page starts at the PPD's quarter-inch margin, so almost every
band begins with blank space and is placed by `ESC $`.

Two bugs in the filter, which would show on any printer:

- **The last band of a page is lost when it is not full**
  ([OpenPrinting/cups#1843](https://github.com/OpenPrinting/cups/issues/1843)).
  A band is copied out only when its eighth row arrives, and `EndPage` prints only copied
  bands. A Letter page at 72 dpi is 94½ bands, so its last four rows never
  print: the 14-17 dots every model misses below.
- **The Oki 9-pin driver is the Epson one**
  ([OpenPrinting/cups#1844](https://github.com/OpenPrinting/cups/issues/1844)).
  The filter sends `ESC { A` (Oki's select-Epson-emulation) only if the PPD's nickname contains
  "OKIDATA"; `okidata9.ppd`'s is "Oki 9-Pin Series", so its bytes are
  byte for byte the Epson driver's.

### How each model prints it

Fidelity, Letter, on sheets:

| Model | 60 dpi | 120 dpi | 240 dpi | Without `ESC $` | Why |
|---|---|---|---|---|---|
| Star LC-10, LC-10 Colour | 1.000 | 1.000 | 1.000 | 1.000 | Has `ESC $` (manual, firmware) |
| Epson FX-80 | 0.76 | 0.25 | 0.29 | 1.000 | No `ESC $` (manual); its arguments print |
| Epson LX-800 | 0.76 | 0.25 | 0.29 | 1.000 | Firmware reads `ESC $` and its two bytes and does nothing ($11B6) |
| Panasonic KX-P1080, KX-P1080U | 0.76 | 0.25 | 0.29 | 1.000 | Firmware's escape table sends `ESC $` to `esc_unknown` ($3B7B), which drops the ESC alone; its arguments print |
| Centronics GLP II, M-1109, VP2100, PRN-M09 | 0.76 | 0.25 | 0.29 | 1.000 | No `ESC $` (manual: an unknown letter is dropped with the ESC, p. 24) |
| Centronics GLP, M-1009, Schneider NLQ401 | < 0.1 | < 0.1 | < 0.1 | < 0.1 | Firmware has no `ESC *` (its escapes run `-` to `Z`), keeps seven bits of each byte and prints images on seven pins |
| IBM Proprinter II | < 0.1 | < 0.1 | < 0.1 | < 0.1 | Not an Epson printer |
| Commodore MPS-803 | < 0.1 | < 0.1 | < 0.1 | < 0.1 | Not an Epson printer |

A garbled page's score depends on how its dots happen to line up, so
only its being far from 1 means anything. Without `ESC $`, every ESC/P
model prints the driver's pages exactly, short
only of the filter's lost band: every other command it sends is right. Of
these printers only the LC-10 can print this driver's pages; a real LX-800
garbles them as Papyrium's does. Serve the LC-10 for it:

```sh
papyrium serve --model star-lc10 -M stationery=sheet
```

## Ghostscript's devices

| Device | What it sends | Models |
|---|---|---|
| `epson` | `ESC K`, `L` (`ESC *` 3 at 240 dpi), CR, `ESC J`, `ESC D` and HT to skip white space | Every ESC/P model prints every dot of the bytes, checked by decoding them by hand at 60 and 120 dpi |
| `eps9high` (240x216) | `ESC * 3`, `ESC D` and HT, CR, and `ESC J` 1 and 22, three passes a band | ESC/P models 1.000 |
| `ibmpro` (120x72) | `ESC L`, CR, `ESC 3`, `ESC J` | 1.000 on every ESC/P model and the IBM Proprinter II |
| `ibmpro` (240x72) | `ESC * 3` | ESC/P models 1.000; the Proprinter II garbles it, rightly: IBM's technical reference lists `ESC *` as not on the Proprinter or Proprinter II (p. 3-10), only the 24-wire X24 and XL24's alternate graphics mode |

Ghostscript's raster is its own rendering of the page (`pbmraw`), not the
device's, so it is compared in black only, and is not always the device's
picture: at 60 dpi the `epson` device lays the page out narrower than
`pbmraw` does, and it clips at 7¾ inches. Where a Ghostscript comparison
falls short, decode the bytes before blaming a model.

## A new printer

Run `fidelity.py` with the drivers its users would have used: CUPS's for
an Epson or Oki, Ghostscript's for the printers it names, others' PPDs by
file. A shortfall on one model and not on the others that share its
language points to that model; on every model at once, to the driver or
the comparison. Check what the printer's firmware or manual says the
command does before changing the model.
