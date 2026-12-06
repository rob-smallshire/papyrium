"""Showing a serial sender that the printer is busy, as 1980s serial printers did.

A serial printer told the computer to stop by dropping DTR (pin 20), by
sending XOFF (DC3), or both at once, and to go on by raising DTR and
sending XON (DC1). The Epson EX-800 and the Brother M-1109 do both
together, so a computer watching either one is paced; the IBM Proprinter's
serial card offers either. A BBC Micro is paced by DTR, which its printer
cable takes to the BBC's CTS.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Protocol

from papyrium.core.channel import ChunkChannel
from papyrium.exception import ConfigurationError

__all__ = [
    "XON",
    "XOFF",
    "BUSY_SIGNALS",
    "Line",
    "PacedInput",
    "PausableLine",
    "Pacing",
    "parse_busy",
]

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


class PausableLine(Line, Protocol):
    """A serial line whose reading can be stopped and started again."""

    def pause_reading(self) -> None:
        """Stop taking bytes from the sender."""

    def resume_reading(self) -> None:
        """Take bytes from the sender again."""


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


#: Bytes waiting at which reading stops altogether, for a sender that ignores busy.
STOP_READING_BYTES = 64 * 1024

_CHUNK_SIZE = 4096


class PacedInput:
    """Holds what a serial sender sends until it is read, pacing the sender meanwhile.

    Bytes handed to :meth:`receive` are iterated in order, and pacing
    follows the count received but not yet taken by the reader. A sender
    that ignores busy until *stop_reading* bytes wait has its line paused
    until they drop to the low-water mark.

    The line may come and go, as a device unplugged or a connection
    ended; call :meth:`line_opened` each time it is opened.
    """

    def __init__(
        self,
        line: PausableLine,
        *,
        busy: frozenset[str],
        high_water: int,
        low_water: int,
        stop_reading: int = STOP_READING_BYTES,
        capacity: int = 16,
    ) -> None:
        self._line = line
        self._pacing = Pacing(line, busy=busy, high_water=high_water, low_water=low_water)
        self._low_water = low_water
        self._stop_reading = stop_reading
        self._channel = ChunkChannel(capacity)
        self._received = bytearray()
        self._arrived = asyncio.Event()
        self._unread = 0
        self._reading_stopped = False
        self._pump: asyncio.Task | None = None
        #: Where the bytes come from, for messages, such as a device's name.
        self.place = "the serial line"

    def open(self) -> None:
        """Start handing on what is received."""
        self._pump = asyncio.create_task(self._hand_on())

    async def close(self) -> None:
        """Stop, ending iteration once what was handed on has been read."""
        if self._pump is not None:
            self._pump.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._pump
            self._pump = None
        self._channel.close()

    def line_opened(self) -> None:
        """Show a newly opened line whether the printer is ready."""
        if self._reading_stopped:
            self._line.pause_reading()
        self._pacing.start()
        self._pacing.waiting(self._unread)

    def receive(self, data: bytes) -> None:
        """Take *data* from the sender."""
        if not data:
            return
        self._received += data
        self._unread += len(data)
        self._arrived.set()
        self._pacing.waiting(self._unread)
        if self._unread >= self._stop_reading and not self._reading_stopped:
            logger.warning(
                "%d bytes are waiting from %s and the sender has not stopped for busy; "
                "reading stops until they are read",
                self._unread,
                self.place,
            )
            self._reading_stopped = True
            self._line.pause_reading()

    def __aiter__(self) -> AsyncIterator[bytes]:
        return _Chunks(self)

    def _taken(self, chunk: bytes) -> None:
        self._unread -= len(chunk)
        self._pacing.waiting(self._unread)
        if self._reading_stopped and self._unread <= self._low_water:
            self._reading_stopped = False
            self._line.resume_reading()

    async def _hand_on(self) -> None:
        while True:
            await self._arrived.wait()
            chunk = bytes(self._received[:_CHUNK_SIZE])
            del self._received[:_CHUNK_SIZE]
            if not self._received:
                self._arrived.clear()
            await self._channel.send(chunk)


class _Chunks:
    """Iterates the chunks handed on, noting each one taken so pacing can follow."""

    def __init__(self, paced_input: PacedInput) -> None:
        self._paced_input = paced_input
        self._chunks = aiter(paced_input._channel)

    def __aiter__(self) -> _Chunks:
        return self

    async def __anext__(self) -> bytes:
        chunk = await anext(self._chunks)
        self._paced_input._taken(chunk)
        return chunk
