"""RFC 2217 transport: a serial printer's input, reached over the network."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

import serial
from serial.rfc2217 import PortManager

from papyrium.core.transport import Endpoint, Transport
from papyrium.exception import ConfigurationError
from papyrium.transport.raw_tcp import TcpListener
from papyrium.transport.serial.pacing import PacedInput, parse_busy

__all__ = ["Rfc2217Transport", "DEFAULT_PORT", "RFC2217"]

logger = logging.getLogger(__name__)

#: The protocol a sender speaks: Telnet with RFC 2217's COM-PORT-OPTION.
RFC2217 = "rfc2217"

#: No port is registered for RFC 2217; this one is named after it.
DEFAULT_PORT = 2217

_READ_SIZE = 4096


class Rfc2217Transport(Transport):
    """An RFC 2217 server, standing in for a serial printer's cable.

    Senders connect as RFC 2217 clients, such as an emulator's serial port
    bridged to the network, and the printer is the serial port they reach.
    The settings a sender asks for (baud rate, framing, flow control) are
    accepted and logged: bytes, not bits, cross the connection, so they
    change nothing. A sender that speaks no Telnet is read as it is, but
    for any 255 byte, which Telnet reserves.

    The printer shows the sender it is busy as the serial transport does:
    once ``high-water`` bytes wait to be read it sends XOFF and reports
    CTS, DSR and DCD dropped, as a serial printer dropping DTR and RTS
    would be seen through a null modem, and once no more than ``low-water``
    wait it sends XON and reports them raised. TCP's own flow control
    stands behind them.

    One connection is read at a time, as a real printer has one input; a
    later connection waits until the earlier one ends. A connection whose
    sender has vanished without closing is dropped once it stops answering
    TCP keepalive checks. A disconnect does not end a job.

    Options: ``host`` (default ``localhost``; empty for every interface),
    ``port`` (default 2217; 0 picks a free port), ``busy`` (dtr+xonxoff,
    dtr, xonxoff or none; dtr+xonxoff), ``high-water`` (2048),
    ``low-water`` (512).
    """

    def __init__(
        self,
        name: str,
        *,
        host: str = "localhost",
        port: int = DEFAULT_PORT,
        busy: str = "dtr+xonxoff",
        high_water: int = 2048,
        low_water: int = 512,
        capacity: int = 16,
        **kwargs,
    ) -> None:
        super().__init__(name=name, **kwargs)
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
        self._listener = TcpListener(host, port, self._serve, what="RFC 2217")
        self._session: _Session | None = None
        self._reading = asyncio.Event()
        self._reading.set()

    @property
    def host(self) -> str:
        return self._listener.host

    @property
    def port(self) -> int:
        """The listening port; the bound port once open if 0 was asked for."""
        return self._listener.port

    @property
    def busy(self) -> frozenset[str]:
        """How the sender is shown the printer is busy: ``dtr``, ``xonxoff``, both or neither."""
        return self._busy

    @classmethod
    def all_interfaces_options(cls) -> dict[str, str]:
        return {"host": ""}

    @classmethod
    def endpoint_protocols(cls) -> tuple[str, ...]:
        return (RFC2217,)

    def endpoints(self) -> tuple[Endpoint, ...]:
        addresses = self._listener.addresses()
        if not addresses:
            return ()
        return (Endpoint(protocol=RFC2217, port=self.port, addresses=addresses),)

    async def open(self) -> None:
        self._input.open()
        await self._listener.open()

    async def close(self) -> None:
        await self._listener.close()
        await self._input.close()

    def __aiter__(self) -> AsyncIterator[bytes]:
        return aiter(self._input)

    # The line that pacing signals on.

    def set_ready_lines(self, ready: bool) -> bool:
        # With no sender connected there is no one to tell; the next is
        # told afresh when it connects.
        if self._session is not None:
            self._session.show_ready(ready)
        return True

    def send(self, data: bytes) -> None:
        if self._session is not None:
            self._session.send(data)

    def pause_reading(self) -> None:
        self._reading.clear()

    def resume_reading(self) -> None:
        self._reading.set()

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer
    ) -> None:
        self._session = _Session(writer, peer)
        self._input.place = str(peer)
        try:
            self._input.line_opened()
            while True:
                await self._reading.wait()
                chunk = await reader.read(_READ_SIZE)
                if not chunk:
                    break
                self._input.receive(self._session.filter(chunk))
        finally:
            self._session = None


class _Session:
    """One sender's connection: its Telnet state and the serial port it sees."""

    def __init__(self, writer: asyncio.StreamWriter, peer: Any) -> None:
        self._writer = writer
        self._peer = peer
        self._port = _PrinterPort()
        # PortManager is pyserial's RFC 2217 server: it answers the
        # sender's negotiation, setting what it asks for on the port, and
        # reports the port's modem lines to it.
        self._manager = PortManager(self._port, writer)
        self._settings = self._port.settings()

    def filter(self, data: bytes) -> bytes:
        """What *data* carries for the printer, once Telnet has taken its part."""
        payload = b"".join(self._manager.filter(data))
        settings = self._port.settings()
        if settings != self._settings:
            self._settings = settings
            logger.info("%s asks for %s", self._peer, _describe(settings))
        return payload

    def show_ready(self, ready: bool) -> None:
        self._port.ready = ready
        self._manager.check_modem_lines()

    def send(self, data: bytes) -> None:
        self._writer.write(b"".join(self._manager.escape(data)))


class _PrinterPort:
    """The serial port a sender reaches: the printer's end of a null-modem cable.

    It holds what the sender asks for, and shows the printer ready or busy
    on the lines a printer's DTR and RTS reach through a null modem: CTS,
    DSR and DCD.
    """

    def __init__(self) -> None:
        self.baudrate = 9600
        self.bytesize = serial.EIGHTBITS
        self.parity = serial.PARITY_NONE
        self.stopbits = serial.STOPBITS_ONE
        self.xonxoff = False
        self.rtscts = False
        # The sender's own lines and break, which the printer does not use.
        self.dtr = True
        self.rts = True
        self.break_condition = False
        self.ready = True

    @property
    def cts(self) -> bool:
        return self.ready

    @property
    def dsr(self) -> bool:
        return self.ready

    @property
    def cd(self) -> bool:
        return self.ready

    @property
    def ri(self) -> bool:
        return False

    def reset_input_buffer(self) -> None:
        # What the printer sends the sender, XON and XOFF, is never held
        # back, so there is nothing to drop.
        pass

    def reset_output_buffer(self) -> None:
        # The sender asks for what it sent and the printer has not yet
        # taken to be dropped; every byte it sends is kept in the job's
        # capture.
        logger.debug("not dropping bytes received, as a purge asks")

    def settings(self) -> dict[str, Any]:
        return {
            "baudrate": self.baudrate,
            "bytesize": self.bytesize,
            "parity": self.parity,
            "stopbits": self.stopbits,
            "flow": "xonxoff" if self.xonxoff else "rtscts" if self.rtscts else "none",
        }


def _describe(settings: dict[str, Any]) -> str:
    """Settings as a printer manual gives them, such as ``9600 baud, 8N1``."""
    stopbits = settings["stopbits"]
    return (
        f"{settings['baudrate']} baud, "
        f"{settings['bytesize']}{settings['parity']}{stopbits:g}, "
        f"flow control {settings['flow']}"
    )
