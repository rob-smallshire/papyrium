"""Raw TCP transport: the JetDirect-style port 9100 byte stream."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
from collections.abc import AsyncIterator

from papyrium.core.channel import ChunkChannel
from papyrium.core.transport import Endpoint, Transport

__all__ = ["RawTcpTransport", "DEFAULT_PORT"]

logger = logging.getLogger(__name__)

#: The protocol a sender speaks: raw bytes over TCP, as AppSocket or JetDirect.
APPSOCKET = "appsocket"

#: The JetDirect / AppSocket raw printing port.
DEFAULT_PORT = 9100

_READ_SIZE = 4096

#: How long a connection may be silent before the kernel checks that the
#: sender is still there, how often it then asks, and how many unanswered
#: checks drop the connection. A sender that vanishes without closing, its
#: power or network lost, would otherwise hold the printer's one input for
#: good; this frees it within half a minute. A sender that is there but
#: quiet answers the checks and keeps its turn.
KEEPALIVE_IDLE_SECONDS = 15
KEEPALIVE_INTERVAL_SECONDS = 5
KEEPALIVE_PROBES = 3


class RawTcpTransport(Transport):
    """Raw TCP printing, by default on port 9100.

    Stands in for a parallel cable. Each connection carries unframed bytes
    with no protocol; flow control is TCP's own, so a printer that stops
    reading stalls the sender. A disconnect does not end the stream, and
    bytes from successive connections continue it.

    One connection is read at a time, as a real printer has one input;
    a later connection waits until the earlier one ends. A connection whose
    sender has vanished without closing is dropped once it stops answering
    TCP keepalive checks, within half a minute of falling silent.

    Options: ``host`` (default ``localhost``; empty for every interface),
    ``port`` (default 9100; 0 picks a free port).
    """

    def __init__(
        self,
        name: str,
        *,
        host: str = "localhost",
        port: int = DEFAULT_PORT,
        capacity: int = 16,
        **kwargs,
    ) -> None:
        super().__init__(name=name, **kwargs)
        self._host = host
        self._port = port
        self._channel = ChunkChannel(capacity)
        self._server: asyncio.Server | None = None
        self._turn = asyncio.Lock()
        self._handlers: set[asyncio.Task] = set()

    @property
    def host(self) -> str:
        return self._host

    @property
    def port(self) -> int:
        """The listening port; the bound port once open if 0 was asked for."""
        return self._port

    @classmethod
    def all_interfaces_options(cls) -> dict[str, str]:
        return {"host": ""}

    @classmethod
    def endpoint_protocols(cls) -> tuple[str, ...]:
        return (APPSOCKET,)

    def endpoints(self) -> tuple[Endpoint, ...]:
        if self._server is None:
            return ()
        addresses = tuple(dict.fromkeys(s.getsockname()[0] for s in self._server.sockets))
        return (Endpoint(protocol=APPSOCKET, port=self._port, addresses=addresses),)

    async def open(self) -> None:
        self._server = await asyncio.start_server(self._handle, self._host, self._port)
        self._port = self._server.sockets[0].getsockname()[1]
        logger.info("listening for raw TCP on %s", _listening_place(self._host, self._port))

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
        for handler in list(self._handlers):
            handler.cancel()
        if self._handlers:
            await asyncio.gather(*self._handlers, return_exceptions=True)
        if self._server is not None:
            await self._server.wait_closed()
            self._server = None
        self._channel.close()

    def __aiter__(self) -> AsyncIterator[bytes]:
        return self._channel

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        handler = asyncio.current_task()
        self._handlers.add(handler)
        peer = writer.get_extra_info("peername")
        _keep_alive(writer.get_extra_info("socket"))
        try:
            async with self._turn:
                logger.info("connection from %s", peer)
                await self._pump(reader, peer)
        finally:
            self._handlers.discard(handler)
            writer.close()
            # A failed connection's close gives back the error it failed with,
            # already logged by _pump.
            with contextlib.suppress(OSError):
                await writer.wait_closed()
            logger.info("connection from %s ended", peer)

    async def _pump(self, reader: asyncio.StreamReader, peer) -> None:
        try:
            while chunk := await reader.read(_READ_SIZE):
                await self._channel.send(chunk)
        except OSError as error:
            # ConnectionError, or TimeoutError when keepalive checks go
            # unanswered.
            logger.warning("connection from %s failed: %s", peer, error)


def _keep_alive(sock: socket.socket) -> None:
    """Have the kernel check that the sender on *sock* is still there when it falls silent.

    The timing is set where the platform allows (Linux, macOS, Windows 10);
    elsewhere its own defaults apply, often two hours.
    """
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    # macOS calls the idle time TCP_KEEPALIVE.
    idle_option = getattr(socket, "TCP_KEEPIDLE", None) or getattr(socket, "TCP_KEEPALIVE", None)
    for option_name, option, value in (
        ("idle time", idle_option, KEEPALIVE_IDLE_SECONDS),
        ("interval", getattr(socket, "TCP_KEEPINTVL", None), KEEPALIVE_INTERVAL_SECONDS),
        ("probe count", getattr(socket, "TCP_KEEPCNT", None), KEEPALIVE_PROBES),
    ):
        if option is None:
            logger.debug("keepalive %s cannot be set here; the system's applies", option_name)
            continue
        try:
            sock.setsockopt(socket.IPPROTO_TCP, option, value)
        except OSError as error:
            logger.debug("keepalive %s not set (%s); the system's applies", option_name, error)


def _listening_place(host: str, port: int) -> str:
    return f"{host}:{port}" if host else f"every interface, port {port}"
