"""LX800Interpreter: ESC/P as the Epson LX-800's firmware obeys it.

Written from the printer's program ROM, in which each rule here was read;
docs/epson-lx800.md describes them and tools/lx800-rom/lx800-map.txt says
where they are.
"""

from __future__ import annotations

import logging
from collections.abc import Generator

from papyrium.core.dotfont import Glyph
from papyrium.core.page import inches
from papyrium.language.escp.interpreter import (
    _BLANK,
    CAN,
    CONDENSED_WIDTH,
    DEL,
    GRAPHICS_STEP,
    ITALIC,
    PICA_WIDTH,
    ArgumentReader,
    EscpInterpreter,
    UserCharacter,
)

logger = logging.getLogger(__name__)

#: The codes that can be redefined: ":" to "?".
_USER_LOCATIONS = range(0x3A, 0x40)

#: The least distance between the margins, and between regular tab stops.
_LEAST_ROOM = inches(1) // 5

#: The furthest apart ESC e sets horizontal tab stops: 3060/1440 inch.
_WIDEST_TAB_STEP = 3060 * (inches(1) // 1440)

#: A download character of near letter quality: its columns, and bytes in each.
_NLQ_COLUMNS = 12
_NLQ_COLUMN_BYTES = 3

_EM = 0x19

#: ESC a 3: both margins straight. It turns off HT, BS, DEL and CAN.
_FULL = 3


class _IgnoredCommand(Exception):
    """An on/off argument was neither, so the printer drops the command."""


class LX800Interpreter(EscpInterpreter):
    """Interprets ESC/P as the LX-800 does."""

    # -- State ------------------------------------------------------------

    def _power_on(self) -> None:
        # ESC @ keeps the download characters, each quality's apart; None is
        # a copy of the ROM's character.
        self._downloads: dict[bool, dict[int, UserCharacter | None]] = {False: {}, True: {}}
        super()._power_on()

    def _initialise(self) -> None:
        super()._initialise()
        mechanism = self._mechanism
        # Only a printer switched on in condensed starts with a shorter line.
        self._short_line = mechanism.condensed and not mechanism.near_letter_quality
        self._right_margin = (
            mechanism.condensed_columns * CONDENSED_WIDTH if self._short_line else self._full_width
        )
        # One flag says whether both HT and VT use their lists of stops or
        # their regular ones, so setting either kind changes both.
        self._stops_listed = False
        self._own_horizontal_stops = False
        self._horizontal_step = 0
        self._vertical_step = 0
        self._listed_channels: dict[int, list[int]] = {}
        self._channel = 0
        self._image_start: int | None = None
        self._wrapping = False

    @property
    def _full_width(self) -> int:
        return self._mechanism.columns * PICA_WIDTH

    # -- Commands and their arguments -------------------------------------

    def _escape(self, command: int) -> ArgumentReader:
        if (command < 0x20 and command != _EM) or command == DEL:
            # A control code does the same after ESC as alone.
            yield from self._control(command)
            return
        try:
            yield from super()._escape(command)
        except _IgnoredCommand:
            logger.debug("ignoring ESC %r: its argument is neither on nor off", chr(command))

    def _control(self, code: int) -> ArgumentReader:
        if code in (CAN, DEL) and self._justification == _FULL:
            return
        yield from super()._control(code)

    def _flag(self, value: int) -> bool:
        value &= 0x7F
        if value in (0, ord("0")):
            return False
        if value in (1, ord("1")):
            return True
        raise _IgnoredCommand

    def _esc_master_select(self) -> ArgumentReader:
        yield from super()._esc_master_select()
        self._one_line_double_width = False

    def _esc_character_table(self) -> ArgumentReader:
        self._graphics_table = self._flag((yield))

    def _esc_character_set(self) -> ArgumentReader:
        n = (yield) & 0x7F
        if n < len(self._mechanism.character_sets):
            self._character_set = self._mechanism.character_sets[n]
        else:
            logger.debug("ignoring international character set %d", n)

    def _esc_typeface(self) -> ArgumentReader:
        self._typeface = int(self._flag((yield)))

    def _is_emphasized(self) -> bool:
        """Emphasized prints in elite too; only near letter quality masks it here."""
        return self._emphasized and not self._nlq

    # -- Download characters ----------------------------------------------

    def _esc_select_user_set(self) -> ArgumentReader:
        self._user_set_selected = self._flag((yield))

    def _esc_define_user_characters(self) -> ArgumentReader:
        """ESC & 0 c1 c2: define characters in the quality selected. A range
        not wholly within the six codes is read and ignored."""
        self._print_line()
        zero = yield
        first = yield
        last = yield
        if zero or last < first:
            logger.debug("ignoring ESC & %d %d %d", zero, first, last)
            return
        wanted = first in _USER_LOCATIONS and last in _USER_LOCATIONS
        nlq = self._nlq
        for location in range(first, last + 1):
            read = self._read_nlq_character if nlq else self._read_draft_character
            character = yield from read()
            if wanted and character is not None:
                self._downloads[nlq][location] = character

    def _read_draft_character(self) -> Generator[None, int, UserCharacter | None]:
        attribute = yield
        columns = []
        for _ in range(11):
            columns.append((yield))
        return self._draft_user_character(attribute, columns)

    def _read_nlq_character(self) -> Generator[None, int, UserCharacter | None]:
        """Three attributes, only the second of which, the number of columns,
        is used, then three bytes a column: 18 rows from the top."""
        yield
        width = yield
        yield
        dots = set()
        for column in range(width):
            bits = 0
            for _ in range(_NLQ_COLUMN_BYTES):
                bits = bits << 8 | (yield)
            if column < _NLQ_COLUMNS:
                # The columns are 1/120 inch apart, two of the NLQ font's.
                dots |= {(2 * column, row) for row in range(18) if bits & (0x800000 >> row)}
        if not width:
            return None
        return UserCharacter(Glyph(frozenset(dots)), 0, _NLQ_COLUMNS - 1, nlq=True)

    def _esc_copy_rom(self) -> ArgumentReader:
        self._print_line()
        arguments = []
        for _ in range(3):
            arguments.append((yield))
        if any(arguments):
            logger.debug("ignoring ESC : %s", arguments)
            return
        self._downloads[self._nlq] = dict.fromkeys(_USER_LOCATIONS)

    def _glyph_source(self, location: int) -> tuple:
        if not self._user_set_selected or location not in _USER_LOCATIONS:
            return ("rom", location & ~ITALIC)
        downloads = self._downloads[self._nlq]
        if location not in downloads:
            return _BLANK
        return ("rom", location) if downloads[location] is None else ("ram", location)

    def _user_character(self, location: int) -> UserCharacter:
        return self._downloads[self._nlq][location]

    # -- Margins ----------------------------------------------------------

    def _esc_right_margin(self) -> ArgumentReader:
        right = (yield) * self._tab_unit()
        if self._left_margin + _LEAST_ROOM <= right <= self._full_width:
            self._right_margin = right
            self._short_line = False
            self._cancel()
        else:
            logger.debug("ignoring a right margin out of range")

    def _esc_left_margin(self) -> ArgumentReader:
        if self._short_line:
            self._right_margin = self._full_width
        left = (yield) * self._tab_unit()
        if left + _LEAST_ROOM <= self._right_margin:
            self._left_margin = left
            self._short_line = False
            self._own_horizontal_stops = False
            self._cancel()
        else:
            logger.debug("ignoring a left margin out of range")

    def _cancel(self) -> None:
        """Discard the text in the buffer and return to the left margin."""
        self._line.clear()
        self._x = self._left_margin

    # -- Horizontal motion ------------------------------------------------

    def _esc_horizontal_tabs(self) -> ArgumentReader:
        self._own_horizontal_stops = self._stops_listed = True
        width = self._tab_unit()
        columns = yield from self._read_stop_list(self._mechanism.horizontal_tab_stops)
        self._tabs = [column * width for column in columns]

    def _read_stop_list(self, limit: int) -> Generator[None, int, list[int]]:
        """Stops up to a NUL or one not beyond the last, or *limit* of them
        and the byte after."""
        stops: list[int] = []
        while True:
            n = yield
            if len(stops) == limit or n == 0 or (stops and n <= stops[-1]):
                return stops
            stops.append(n)

    def _horizontal_tab(self) -> None:
        if self._justification == _FULL:
            return
        self._print_line()
        self._image_start = None
        if self._own_horizontal_stops and self._stops_listed:
            stops = [self._left_margin + tab for tab in self._tabs]
            following = [stop for stop in stops if self._x < stop < self._right_margin]
        else:
            step = self._horizontal_step if self._own_horizontal_stops else 8 * self._tab_unit()
            if not step:
                return
            stop = self._left_margin + ((self._x - self._left_margin) // step + 1) * step
            following = [stop] if stop <= self._right_margin else []
        if following:
            self._x = following[0]

    def _backspace(self) -> None:
        """Back a character, or to the start of a bit image just printed."""
        if self._justification == _FULL:
            return
        self._print_line()
        back = self._x - self._tab_unit() if self._image_start is None else self._image_start
        self._image_start = None
        if back >= self._left_margin:
            self._x = back

    def _print_location(self, location: int) -> None:
        self._image_start = None
        super()._print_location(location)

    def _esc_skip(self) -> ArgumentReader:
        """Move right *s* columns (0), or feed *s* lines (1) without a carriage return."""
        if self._flag((yield)):
            self._print_line()
            self._advance(((yield) & 0x7F) * self._line_spacing)
            return
        if self._justification == _FULL:
            return
        s = (yield) & 0x7F
        if not s:
            return
        self._print_line()
        x = self._x + s * self._tab_unit()
        if x < self._right_margin:
            self._x = x
        else:
            self._line_feed()

    # -- Vertical motion --------------------------------------------------

    def _advance(self, distance: int) -> None:
        """Every feed, not only a line's, skips the perforation."""
        position = self._y + distance - self._form_top
        if self._form_length - self._skip_perforation <= position < self._form_length:
            distance += self._form_length - position
        super()._advance(distance)

    def _esc_line_spacing_72(self) -> ArgumentReader:
        n = (yield) & 0x7F
        if n <= 85:
            self._line_spacing = n * self._mechanism.pin_pitch
        else:
            logger.debug("ignoring line spacing of %d/72 inch", n)

    def _esc_form_length(self) -> ArgumentReader:
        n = (yield) & 0x7F
        form_length = n * self._line_spacing
        if n == 0:
            length_inches = (yield) & 0x7F
            if not 1 <= length_inches <= 22:
                logger.debug("ignoring a form length of %d inches", length_inches)
                return
            form_length = inches(length_inches)
        if not form_length:
            logger.debug("ignoring a zero form length")
            return
        self._set_top_of_form()
        self._skip_perforation = 0
        self._form_length = form_length

    def _esc_skip_perforation(self) -> ArgumentReader:
        skip = ((yield) & 0x7F) * self._line_spacing
        if 0 < skip < self._form_length:
            self._skip_perforation = skip
        else:
            logger.debug("ignoring a skip-over-perforation out of range")

    def _store_vertical_tabs(self, channel: int) -> ArgumentReader:
        channel &= 0x7F
        if channel >= 8:
            logger.debug("ignoring vertical tabs for channel %d", channel)
            return
        self._stops_listed = True
        spacing = self._line_spacing
        lines = yield from self._read_stop_list(16)
        self._listed_channels[channel] = [line * spacing for line in lines]

    def _esc_select_vertical_tab_channel(self) -> ArgumentReader:
        channel = (yield) & 0x7F
        if channel < 8:
            self._stops_listed = True
            self._channel = channel
        else:
            logger.debug("ignoring unknown vertical tab channel %d", channel)

    def _esc_regular_tabs(self) -> ArgumentReader:
        """Tab stops every *s* columns (0) or lines (1)."""
        vertical = self._flag((yield))
        s = (yield) & 0x7F
        step = s * (self._line_spacing if vertical else self._tab_unit())
        if vertical and step < self._form_length:
            self._vertical_step = step
            self._stops_listed = False
        elif not vertical and _LEAST_ROOM <= step <= _WIDEST_TAB_STEP:
            self._horizontal_step = step
            self._own_horizontal_stops = True
            self._stops_listed = False
        else:
            logger.debug("ignoring tab stops every %d columns or lines", s)

    def _vertical_tab(self) -> None:
        position = self._y - self._form_top
        if not self._stops_listed:
            if not self._vertical_step:
                self._line_feed()
                return
            stop = (position // self._vertical_step + 1) * self._vertical_step
            self._feed_to(stop if stop < self._form_length else None)
            return
        stops = self._listed_channels.get(self._channel)
        if stops is None:
            self._line_feed()
        elif not stops:
            # A channel whose stops were cleared only returns the carriage.
            self._carriage_return()
        else:
            bottom = self._form_length - self._skip_perforation
            stop = next((stop for stop in stops if stop > position), None)
            self._feed_to(stop if stop is not None and stop < bottom else None)

    def _feed_to(self, stop: int | None) -> None:
        """Feed to *stop* on the form, or to the next form."""
        if stop is None:
            self._form_feed()
            return
        self._end_line()
        self._x = self._left_margin
        self._one_line_double_width = False
        self._advance(stop - (self._y - self._form_top))

    # -- Justification ----------------------------------------------------

    def _esc_justify(self) -> ArgumentReader:
        """Justify lines from the next one on, starting a new line."""
        n = (yield) & 0x0F
        if n <= _FULL:
            self._line_feed()
            self._justification = n
        else:
            logger.debug("ignoring justification %d", n)

    def _wrap(self) -> None:
        self._wrapping = True
        super()._wrap()
        self._wrapping = False

    def _justify(self) -> None:
        spare = self._right_margin - self._x
        if self._justification == _FULL:
            # A line that ends early is spread only if it is three quarters full.
            if self._wrapping or 4 * spare <= self._right_margin - self._left_margin:
                super()._justify()
        elif self._justification and spare > 0:
            # Spaces at the end of the line count as part of it.
            self._shift_line(spare // 2 if self._justification == 1 else spare)

    # -- Bit images -------------------------------------------------------

    def _esc_graphics(self) -> ArgumentReader:
        mode = (yield) & 0x0F
        yield from self._read_graphics(mode)

    def _esc_reassign_graphics(self) -> ArgumentReader:
        letter = chr((yield))
        mode = (yield) & 0x0F
        if letter in self._graphics_modes and mode in self._mechanism.graphics_modes:
            self._graphics_modes[letter] = mode

    def _graphics(self, mode: int, columns: list[int], *, nine_pin: bool) -> None:
        if not columns or mode not in self._mechanism.graphics_modes:
            return
        if self._x + GRAPHICS_STEP[mode] > self._right_margin:
            # No room for a single column: the image starts the next line.
            self._line_feed()
        self._print_line()
        start = self._x
        super()._graphics(mode, columns, nine_pin=nine_pin)
        self._image_start = start
