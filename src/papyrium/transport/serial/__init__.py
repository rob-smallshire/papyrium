"""Serial transport: the bytes a computer sends a serial printer."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Any

import serial

from papyrium.core.transport import Transport
from papyrium.exception import ConfigurationError
from papyrium.transport.serial import _pyserial_asyncio as shim
from papyrium.transport.serial.pacing import PacedInput, parse_busy

__all__ = ["SerialTransport", "DEFAULT_BAUDRATE"]

logger = logging.getLogger(__name__)

#: 9600 baud, the factory setting of the IBM Proprinter's serial card and
#: the Epson EX-800, and the BBC Micro's own default.
DEFAULT_BAUDRATE = 9600

#: Busy once this many bytes wait to be read, and ready again at the low-water mark.
DEFAULT_HIGH_WATER = 2048
DEFAULT_LOW_WATER = 512

#: How long closing waits for the device to be closed.
_CLOSE_SECONDS = 2.0

_PARITIES = {"none": serial.PARITY_NONE, "odd": serial.PARITY_ODD, "even": serial.PARITY_EVEN}
_BYTESIZES = (7, 8)
_STOPBITS = (1, 2)


class SerialTransport(Transport):
    """A serial line, such as a USB adapter's, as a 1980s serial printer's input.

    Stands in for a serial printer's interface: the device is a serial
    port (``/dev/ttyUSB0``, ``COM3``), one end of a virtual null-modem
    pair, or any pyserial URL (``socket://``; ``rfc2217://`` with
    pyserial-asyncio 1.0). Its settings are those a printer's interface
    switches made, by default 9600 baud, 8 data bits, no parity, 1 stop bit.

    The printer shows the sender it is busy, as 1980s serial printers did,
    by dropping DTR (and RTS with it) and sending XOFF once ``high-water``
    bytes wait to be read, and shows it is ready again, raising them and
    sending XON, once no more than ``low-water`` wait. It shows it is ready
    when the device is opened.

    A device that is not there yet is waited for, and one that goes away,
    as a USB adapter unplugged, is opened again when it returns; neither
    ends a job.

    Options: ``device`` (required), ``baudrate`` (9600), ``bytesize`` (7 or
    8; 8), ``parity`` (none, odd or even; none), ``stopbits`` (1 or 2; 1),
    ``busy`` (dtr+xonxoff, dtr, xonxoff or none; dtr+xonxoff),
    ``high-water`` (2048), ``low-water`` (512), ``reopen-interval``
    (seconds, 1).
    """

    def __init__(
        self,
        name: str,
        *,
        device: str = "",
        baudrate: int = DEFAULT_BAUDRATE,
        bytesize: int = 8,
        parity: str = "none",
        stopbits: int = 1,
        busy: str = "dtr+xonxoff",
        high_water: int = DEFAULT_HIGH_WATER,
        low_water: int = DEFAULT_LOW_WATER,
        reopen_interval: float = 1.0,
        capacity: int = 16,
        **kwargs,
    ) -> None:
        super().__init__(name=name, **kwargs)
        if not device:
            raise ConfigurationError(f"{name!r} needs a serial device: give its device option")
        if reason := shim.unsupported_reason(device):
            raise ConfigurationError(f"{name!r} cannot open {device}: {reason}")
        _require(name, "baudrate", baudrate, baudrate > 0, "a positive number")
        _require(name, "bytesize", bytesize, bytesize in _BYTESIZES, "7 or 8")
        _require(name, "parity", parity, parity.lower() in _PARITIES, "none, odd or even")
        _require(name, "stopbits", stopbits, stopbits in _STOPBITS, "1 or 2")
        _require(name, "reopen-interval", reopen_interval, reopen_interval > 0, "positive")
        self._device = device
        self._settings: dict[str, Any] = {
            "baudrate": baudrate,
            "bytesize": bytesize,
            "parity": _PARITIES[parity.lower()],
            "stopbits": stopbits,
            # The transport paces the sender itself; the driver neither
            # handshakes nor takes XON and XOFF out of what arrives.
            "xonxoff": False,
            "rtscts": False,
            "dsrdtr": False,
        }
        self._busy = parse_busy(busy)
        try:
            self._input = PacedInput(
                self,
                busy=self._busy,
                high_water=high_water,
                low_water=low_water,
                capacity=capacity,
            )
        except ValueError as error:
            raise ConfigurationError(f"{name!r}: {error}") from error
        self._input.place = device
        self._reopen_interval = reopen_interval
        self._line: asyncio.Transport | None = None
        self._lost = asyncio.Event()
        self._closing = False
        self._failure: str | None = None
        self._tasks: list[asyncio.Task] = []

    @property
    def device(self) -> str:
        return self._device

    @property
    def settings(self) -> dict[str, Any]:
        """The pyserial settings the device is opened with."""
        return dict(self._settings)

    @property
    def busy(self) -> frozenset[str]:
        """How the sender is shown the printer is busy: ``dtr``, ``xonxoff``, both or neither."""
        return self._busy

    async def open(self) -> None:
        self._input.open()
        await self._open_line()
        self._tasks = [asyncio.create_task(self._keep_open())]

    async def close(self) -> None:
        self._closing = True
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks = []
        if self._line is not None:
            # Abort rather than close: output the far end never takes, such
            # as an XON it does not read, would keep a close from finishing.
            shim.abort(self._line)
            try:
                await asyncio.wait_for(self._lost.wait(), _CLOSE_SECONDS)
            except TimeoutError:
                logger.warning("%s did not close within %g seconds", self._device, _CLOSE_SECONDS)
            self._line = None
        await self._input.close()

    def __aiter__(self) -> AsyncIterator[bytes]:
        return aiter(self._input)

    # The line that pacing signals on.

    def set_ready_lines(self, ready: bool) -> bool:
        if self._line is None:
            # No device to tell; it is told afresh when it is opened again.
            return True
        try:
            return shim.set_ready_lines(self._line, ready)
        except OSError as error:
            logger.warning("cannot %s DTR and RTS on %s: %s", _raise(ready), self._device, error)
            return True

    def send(self, data: bytes) -> None:
        if self._line is not None:
            self._line.write(data)

    def pause_reading(self) -> None:
        if self._line is not None:
            self._line.pause_reading()

    def resume_reading(self) -> None:
        if self._line is not None:
            self._line.resume_reading()

    # Opening, and opening again.

    async def _keep_open(self) -> None:
        while True:
            if self._line is not None:
                await self._lost.wait()
            await asyncio.sleep(self._reopen_interval)
            if self._line is None:
                await self._open_line()

    async def _open_line(self) -> None:
        try:
            line, _ = await shim.create_serial_connection(
                lambda: _Receiver(self), self._device, **self._settings
            )
        except (OSError, ValueError) as error:
            # serial.SerialException is an OSError.
            self._report_failure(f"cannot open {self._device}: {error}")
            return
        self._failure = None
        self._lost.clear()
        self._line = line
        logger.info("reading %s at %s", self._device, _describe(self._settings))
        self._input.line_opened()

    def _line_lost(self, line: asyncio.BaseTransport, error: Exception | None) -> None:
        if line is not self._line:
            return
        self._line = None
        self._lost.set()
        if not self._closing:
            cause = f": {error}" if error else ""
            logger.warning("lost %s%s; opening it again when it returns", self._device, cause)

    def _report_failure(self, message: str) -> None:
        # Logged once each time the failure changes, not at every attempt.
        if message != self._failure:
            logger.warning("%s; trying again every %g seconds", message, self._reopen_interval)
            self._failure = message


class _Receiver(asyncio.Protocol):
    """Hands what arrives on the line to the transport."""

    def __init__(self, transport: SerialTransport) -> None:
        self._transport = transport
        self._line: asyncio.BaseTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self._line = transport

    def data_received(self, data: bytes) -> None:
        self._transport._input.receive(data)

    def connection_lost(self, exc: Exception | None) -> None:
        self._transport._line_lost(self._line, exc)


def _require(name: str, option: str, value: Any, condition: bool, expected: str) -> None:
    if not condition:
        raise ConfigurationError(f"{name!r} option {option!r} must be {expected}, not {value!r}")


def _raise(ready: bool) -> str:
    return "raise" if ready else "drop"


def _describe(settings: dict[str, Any]) -> str:
    """Settings as a printer manual gives them, such as ``9600 baud, 8N1``."""
    return (
        f"{settings['baudrate']} baud, "
        f"{settings['bytesize']}{settings['parity']}{settings['stopbits']}"
    )
