"""Showing a serial sender that the printer is busy, as 1980s serial printers did.

A serial printer told the computer to stop by dropping DTR (pin 20), by
sending XOFF (DC3), or both at once, and to go on by raising DTR and
sending XON (DC1). The Epson EX-800 and the Brother M-1109 do both
together, so a computer watching either one is paced; the IBM Proprinter's
serial card offers either. A BBC Micro is paced by DTR, which its printer
cable takes to the BBC's CTS.
"""

from __future__ import annotations

import logging
from typing import Protocol

from papyrium.exception import ConfigurationError

__all__ = ["XON", "XOFF", "BUSY_SIGNALS", "Line", "Pacing", "parse_busy"]

logger = logging.getLogger(__name__)

#: DC1: the printer is ready for more.
XON = b"\x11"

#: DC3: the printer is busy.
XOFF = b"\x13"

#: The ways a printer can show it is busy.
BUSY_SIGNALS = frozenset({"dtr", "xonxoff"})


class Line(Protocol):
    """The serial line pacing signals on."""

    def set_ready_lines(self, ready: bool) -> bool:
        """Raise DTR and RTS if *ready*, else drop them; False if the line has none."""

    def send(self, data: bytes) -> None:
        """Send *data* to the sender."""


def parse_busy(text: str) -> frozenset[str]:
    """The busy signals named by *text*: ``dtr+xonxoff``, ``dtr``, ``xonxoff`` or ``none``."""
    words = [word.strip().lower() for word in text.split("+")]
    if words == ["none"]:
        return frozenset()
    signals = frozenset(words)
    if len(signals) != len(words) or not signals or not signals <= BUSY_SIGNALS:
        raise ConfigurationError(
            f"busy signal {text!r} is not one of dtr+xonxoff, dtr, xonxoff or none"
        )
    return signals


class Pacing:
    """Shows the sender busy while too many bytes wait, and ready once they drain.

    Busy is shown when *high_water* bytes or more are waiting, and ready
    again when *low_water* or fewer are; each change is signalled once.
    RTS follows DTR, so a cable wired from either reaches the sender's CTS.
    With ``xonxoff`` alone the lines stay raised, as on a printer whose
    DTR is high whenever it is working.
    """

    def __init__(
        self, line: Line, *, busy: frozenset[str], high_water: int, low_water: int
    ) -> None:
        if not 0 <= low_water < high_water:
            raise ValueError(
                f"the low-water mark ({low_water}) must be below the high-water mark ({high_water})"
            )
        self._line = line
        self._busy_signals = busy
        self._high_water = high_water
        self._low_water = low_water
        self._busy = False
        self._reported_no_modem_lines = False

    @property
    def busy(self) -> bool:
        return self._busy

    def start(self) -> None:
        """Show the sender the printer is ready, as at power on or once the line is opened."""
        self._busy = False
        self._set_lines(True)
        if "xonxoff" in self._busy_signals:
            self._line.send(XON)

    def waiting(self, count: int) -> None:
        """Note that *count* bytes are waiting, showing busy or ready if that changes."""
        if not self._busy and count >= self._high_water:
            self._show(busy=True)
        elif self._busy and count <= self._low_water:
            self._show(busy=False)

    def _show(self, *, busy: bool) -> None:
        self._busy = busy
        if "dtr" in self._busy_signals:
            self._set_lines(not busy)
        if "xonxoff" in self._busy_signals:
            self._line.send(XOFF if busy else XON)

    def _set_lines(self, ready: bool) -> None:
        if self._line.set_ready_lines(ready) or self._reported_no_modem_lines:
            return
        self._reported_no_modem_lines = True
        if "dtr" in self._busy_signals:
            logger.info(
                "the serial line has no modem lines, so busy is not shown on DTR%s",
                "; XON/XOFF still shows it" if "xonxoff" in self._busy_signals else "",
            )
