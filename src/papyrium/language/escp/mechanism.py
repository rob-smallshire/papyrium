"""EscpMechanism: what a particular ESC/P printer is, as its model describes it."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from fractions import Fraction

from papyrium.core.dotfont import DotFont
from papyrium.core.page import inches
from papyrium.core.stationery import Stationery
from papyrium.language.escp.charsets import (
    FX_CHARACTER_SETS,
    CharacterSet,
    NationalDifferences,
)
from papyrium.language.escp.generator import CharacterGenerator

#: The codes the FX-80 always obeys as controls, even when ESC I makes the
#: other low codes print: BEL, BS, HT, LF, VT, FF, CR, SO, SI, DC1-DC4, CAN, ESC.
FX_CONTROLS = frozenset({7, 8, 9, 10, 11, 12, 13, 14, 15, 17, 18, 19, 20, 24, 27})

#: The characters after ESC of the FX-80's commands.
FX_COMMANDS = frozenset("\x0e\x0f!#%&*-/0123456789:<=>?@ABCDEFGHIJKLMNOPQRSTUWYZ^bijlps")


@dataclass(frozen=True)
class EscpMechanism:
    """A 9-pin ESC/P printer's character ROM, paper, head and switch settings.

    A printer model builds one of these from its options and hands it to
    :class:`~papyrium.language.escp.interpreter.EscpInterpreter`.

    Lengths are in page units (1/4320 inch).
    """

    #: The character ROM.
    font: DotFont
    #: The draft font for elite at fixed pitch, where the printer has its own;
    #: otherwise *font* serves every pitch.
    elite_font: DotFont | None = None
    #: The block and box drawing characters, where the printer keeps them
    #: apart from its draft characters: for any the draft font lacks.
    block_graphics_font: DotFont | None = None
    #: How the printer turns glyphs into dots.
    generator: CharacterGenerator = CharacterGenerator()
    #: Width of the paper.
    paper_width: int = inches(Fraction(17, 2))
    #: Length of each fanfold sheet, perforation to perforation, which is also
    #: the power-on form length.
    sheet_length: int = inches(11)
    #: The kind of paper; None for a blank sheet.
    stationery: Stationery | None = None
    #: From the paper's left edge to the leftmost print position.
    left_offset: int = inches(Fraction(1, 4))
    #: From the top of the sheet to the top of the first line at power-on:
    #: where the operator wound the paper before switching on.
    top_offset: int = 0
    #: Pica columns the head can reach; the power-on right margin.
    columns: int = 80
    #: Condensed characters in a line at the power-on right margin.
    condensed_columns: int = 132
    #: Vertical distance between adjacent pins.
    pin_pitch: int = inches(Fraction(1, 72))
    #: Diameter of a printed dot.
    dot_diameter: int = inches(Fraction(1, 72))
    #: Treat each carriage return as carriage return and line feed.
    auto_line_feed: bool = False
    #: A line feed also returns the head to the left margin.
    line_feed_returns: bool = True
    #: The power-on international character set.
    character_set: CharacterSet = CharacterSet.USA
    #: Power-on skip-over-perforation, in lines; 0 for none.
    skip_perforation_lines: int = 0
    #: Print codes 128-159 as italic characters rather than obey them as controls.
    high_codes_printable: bool = False
    #: Print zero slashed, using the font's U+0030 U+0338 glyph.
    slashed_zero: bool = False
    #: Power on in condensed mode.
    condensed: bool = False
    #: Power on printing emphasized.
    emphasized: bool = False
    #: Obey DC1 and DC3; otherwise the printer is always selected.
    software_select: bool = False
    #: The RAM holds user-defined characters rather than serving as a buffer.
    user_defined_characters: bool = True
    #: The dot row the underline prints on: 8 is the ninth pin, 9 one row below it.
    underline_row: int = 8
    #: The ESC R international sets the printer has, in its own numbering.
    character_sets: tuple[CharacterSet, ...] = FX_CHARACTER_SETS
    #: Where the printer departs from the national sets.
    national_differences: NationalDifferences | None = None
    #: Low codes obeyed as controls even when ESC I makes the others print.
    controls: frozenset[int] = FX_CONTROLS
    #: Power on with vertical tab stops every other line; otherwise VT is LF.
    default_vertical_tabs: bool = True
    #: ESC C also clears the vertical tab stops.
    form_length_clears_vertical_tabs: bool = False
    #: CAN also ends SO's one-line enlarged mode.
    cancel_ends_one_line_enlarged: bool = False
    #: Condensed elite prints at 20 characters an inch; otherwise elite masks condensed.
    condensed_elite: bool = False
    #: The ESC * bit-image modes the printer has.
    graphics_modes: frozenset[int] = frozenset(range(7))
    #: ESC x selects near letter quality.
    nlq: bool = False
    #: Power on printing near letter quality.
    near_letter_quality: bool = False
    #: The near letter quality typefaces, in ESC k order: each 18 rows, the
    #: pins of a first pass on even rows and of a second pass on odd rows,
    #: laid out as the character generator says. None
    #: for a typeface the printer has but Papyrium has no font for, which
    #: prints in the first; with no typefaces, NLQ prints as draft struck
    #: twice.
    nlq_fonts: tuple[DotFont | None, ...] = ()
    #: Near letter quality prints in elite rather than masking it.
    nlq_elite: bool = False
    #: The NLQ typefaces' elite fonts, in ESC k order, where the printer has
    #: them; a typeface without one prints elite from its pica font.
    nlq_elite_fonts: tuple[DotFont | None, ...] = ()
    #: ESC ! bits 6 and 7 set italic and underline.
    master_select_italic_underline: bool = False
    #: A carriage return ends SO's one-line enlarged mode.
    carriage_return_ends_one_line_enlarged: bool = False
    #: ESC l and ESC Q clear the tab stops rather than restore the defaults.
    margins_clear_tabs: bool = False
    #: Power on with codes 128-255 from the IBM PC table rather than the
    #: italic one (ESC t 1).
    graphics_table: bool = False
    #: Elite text may be proportionally spaced, rather than elite masking
    #: proportional spacing.
    proportional_elite: bool = False
    #: Proportional characters always print emphasized.
    proportional_emphasized: bool = True
    #: ESC % takes this many arguments: the FX-80's two, the LC-10's one.
    user_set_arguments: int = 2
    #: ESC & defines NLQ characters when NLQ is selected, each kind erasing
    #: the other, takes its range either way round, and reads but does not
    #: define codes 0-31 and 128-159, as on the Star LC-10.
    user_characters_by_quality: bool = False
    #: The letters of the embedded commands, ((X))n sent as text, the
    #: printer obeys, as the Star LC-10 and LC-10 Colour have them.
    embedded_commands: frozenset[str] = frozenset()
    #: FS begins a command: ignored with the byte after it in ESC/P, as in
    #: the Star LC-10's Standard mode; Star's own in its IBM mode.
    fs_prefix: bool = False
    #: ESC 6 and ESC 7 choose IBM character set #2 or #1 while the IBM table
    #: is in use, rather than whether codes 128-159 print; set #2 prints the
    #: card suits and the section sign among the low codes.
    ibm_character_sets: bool = False
    #: The IBM character set at power on: #2, or #1, in which codes 128-159
    #: are controls.
    ibm_set: int = 2
    #: A colour ribbon is fitted, so ESC r prints in colour.
    colour_ribbon: bool = False
    #: ESC f 0 n moves to column n from the left margin rather than
    #: printing n spaces.
    skip_moves_to_column: bool = False
    #: ESC a justifies only near letter quality lines.
    justify_nlq_only: bool = False
    #: Control codes the printer ignores outright, such as BS and DEL on the
    #: Centronics GLP, rather than obeying as Epson's printers do.
    ignored_controls: frozenset[int] = frozenset()
    #: The characters after ESC of commands the printer ignores with their
    #: arguments, and how many bytes of arguments each has. Those of other
    #: commands it lacks print as text.
    ignored_commands: Mapping[str, int] = field(default_factory=dict)
    #: ESC D skips a stop not beyond the one before, and ends with the
    #: last it may take, rather than ending at the stop out of order.
    tab_stops_skip_out_of_order: bool = False
    #: HT prints spaces up to the next stop, which underline, and starts a
    #: new line for a stop past the end of the line, rather than moving.
    tab_inserts_spaces: bool = False
    #: The line spacing at power on.
    power_on_line_spacing: int = inches(1) // 6
    #: Every byte received loses bit 7, as on the Schneider NLQ401, whose
    #: Amstrad CPC sends seven bits.
    seven_bit_input: bool = False
    #: ESC = makes every byte received count as its code plus 128 until a
    #: NUL, which ends it and prints nothing, rather than clearing bit 7.
    high_shift_until_nul: bool = False
    #: The characters codes 128-255 print, where the printer has its own
    #: upper half; None for the italic table.
    high_characters: str | None = None
    #: ESC 6 and ESC 7 choose these character sets, rather than whether
    #: codes 128-159 print.
    esc_6_and_7_select: tuple[CharacterSet, CharacterSet] | None = None
    #: ESC I n selects near letter quality (3) or draft (1), and ignores
    #: other values, rather than choosing whether control codes print.
    esc_i_selects_nlq: bool = False
    #: ESC A n stores a spacing of n/72 inch for ESC 2 to select, rather than
    #: selecting it, as on the Epson MX-80; ESC 2 alone selects 1/6 inch.
    esc_a_stores_for_esc_2: bool = False
    #: ESC 3 0 leaves the line spacing as it is, rather than setting none.
    esc_3_ignores_zero: bool = False
    #: An on/off argument is on when odd, rather than only for 1 or '1'.
    flags_by_lowest_bit: bool = False
    #: A bit image that does not fit the rest of the line starts the next
    #: one, as text that does not fit does, rather than losing its end.
    graphics_wrap_whole: bool = False
    #: The bits of a bit image count's high byte the printer reads; None for all.
    graphics_count_high_bits: int | None = None
    #: A full line wraps to the next line; otherwise the carriage returns
    #: and the rest prints over it, as the Centronics GLP does with switch
    #: 2-6 off.
    wrap_feeds_line: bool = True
    #: Near letter quality masks superscript and subscript, which print
    #: when it ends, rather than printing them in draft.
    nlq_masks_scripts: bool = False
    #: The horizontal tab stops ESC D sets at most.
    horizontal_tab_stops: int = 32
    #: Underline leaves out the spaces at either end of each underlined run,
    #: a run ending where the printer prints what it has so far: at a change
    #: of underline, emphasized, double strike, script, condensed or near
    #: letter quality, and at the end of the line.
    underline_trims_spaces: bool = False
    #: The printer's own upper half, its high_characters, is never underlined.
    underline_skips_high_characters: bool = False
    #: The ESC command characters this model obeys; None for all that are implemented.
    commands: frozenset[str] | None = None
