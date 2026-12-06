"""Rfc2217Transport, with pyserial's own RFC 2217 client as the sender."""

import asyncio
import socket

import pytest
import serial

from papyrium.core.conformance import TransportConformance, receive
from papyrium.extension import create_extension, namespace_for
from papyrium.transport.rfc2217 import DEFAULT_PORT, Rfc2217Transport
from papyrium.transport.serial.pacing import XOFF, XON

#: How long the client waits for a byte before deciding it is not coming.
TIMEOUT_SECONDS = 2.0


class _Client:
    """pyserial's RFC 2217 client, which blocks, run off the event loop."""

    def __init__(self, port):
        self.port = port

    @classmethod
    async def connect(cls, transport, **settings):
        url = f"rfc2217://127.0.0.1:{transport.port}"
        port = await asyncio.to_thread(
            serial.serial_for_url, url, timeout=TIMEOUT_SECONDS, **settings
        )
        return cls(port)

    async def send(self, data):
        await asyncio.to_thread(self.port.write, data)

    async def read(self, count):
        return await asyncio.to_thread(self.port.read, count)

    async def modem_lines(self):
        """The printer's lines as this computer sees them through a null modem."""

        def lines():
            return {"cts": self.port.cts, "dsr": self.port.dsr, "cd": self.port.cd}

        return await asyncio.to_thread(lines)

    async def disconnect(self):
        # pyserial's close leaves its reader thread in recv until its 5
        # second socket timeout where closing the socket does not wake it,
        # as on macOS. Ending the sending half first has the printer end
        # the connection, and the thread finish, at once.
        self.port._socket.shutdown(socket.SHUT_WR)
        await asyncio.to_thread(self.port._thread.join, TIMEOUT_SECONDS)
        await asyncio.to_thread(self.port.close)


def _make_transport(**options):
    return Rfc2217Transport(name="rfc2217", host="127.0.0.1", port=0, **options)


class TestRfc2217Conformance(TransportConformance):
    def make_transport(self):
        return _make_transport()

    async def connect(self, transport):
        return await _Client.connect(transport)


def test_defaults():
    transport = Rfc2217Transport(name="rfc2217")
    assert (transport.host, transport.port) == ("localhost", DEFAULT_PORT)
    assert transport.busy == {"dtr", "xonxoff"}


def test_is_registered_on_the_transport_axis():
    transport = create_extension("transport", namespace_for("transport"), "rfc2217")
    assert isinstance(transport, Rfc2217Transport)


def test_listens_on_every_interface_when_asked():
    assert Rfc2217Transport.all_interfaces_options() == {"host": ""}
    assert Rfc2217Transport.endpoint_protocols() == ("rfc2217",)


async def test_its_endpoint_speaks_rfc2217():
    async with _make_transport() as transport:
        (endpoint,) = transport.endpoints()
    assert endpoint.protocol == "rfc2217"
    assert endpoint.port == transport.port


@pytest.mark.parametrize("options", [{"busy": "rts"}, {"high_water": 20, "low_water": 20}])
def test_refuses_options_it_cannot_honour(options):
    from papyrium.exception import ConfigurationError

    with pytest.raises(ConfigurationError):
        _make_transport(**options)


async def test_says_it_is_ready_when_a_sender_connects():
    async with _make_transport() as transport:
        client = await _Client.connect(transport)
        try:
            assert await client.modem_lines() == {"cts": True, "dsr": True, "cd": True}
        finally:
            await client.disconnect()


async def test_sends_xon_when_a_sender_connects():
    # pyserial's client discards what arrives while it opens, so a plain
    # connection shows it.
    async with _make_transport() as transport:
        reader, writer = await asyncio.open_connection("127.0.0.1", transport.port)
        try:
            received = b""
            while XON not in received:
                received += await asyncio.wait_for(reader.read(100), TIMEOUT_SECONDS)
        finally:
            writer.close()
            await writer.wait_closed()


async def test_shows_busy_while_bytes_wait_and_ready_once_they_are_read():
    async with _make_transport(high_water=100, low_water=20) as transport:
        client = await _Client.connect(transport)
        try:
            await client.send(bytes(150))
            assert await client.read(1) == XOFF
            assert await client.modem_lines() == {"cts": False, "dsr": False, "cd": False}
            assert await receive(transport, 150) == bytes(150)
            assert await client.read(1) == XON
            assert await client.modem_lines() == {"cts": True, "dsr": True, "cd": True}
        finally:
            await client.disconnect()


async def test_logs_the_settings_the_sender_asks_for(caplog):
    async with _make_transport() as transport:
        with caplog.at_level("INFO"):
            client = await _Client.connect(
                transport,
                baudrate=1200,
                bytesize=serial.SEVENBITS,
                parity=serial.PARITY_EVEN,
                stopbits=serial.STOPBITS_TWO,
            )
            try:
                await client.send(b"X")
                assert await receive(transport, 1) == b"X"
            finally:
                await client.disconnect()
    assert "1200 baud, 7E2" in caplog.text


async def test_a_sender_that_speaks_no_telnet_is_read_as_it_is():
    async with _make_transport() as transport:
        reader, writer = await asyncio.open_connection("127.0.0.1", transport.port)
        try:
            writer.write(b"HELLO\r\n")
            await writer.drain()
            assert await receive(transport, 7) == b"HELLO\r\n"
        finally:
            writer.close()
            await writer.wait_closed()


async def test_a_second_sender_waits_for_the_first_to_end():
    async with _make_transport() as transport:
        first = await _Client.connect(transport)
        await first.send(b"FIRST")
        assert await receive(transport, 5) == b"FIRST"
        with socket.create_connection(("127.0.0.1", transport.port)) as second:
            second.sendall(b"SECOND")
            await first.disconnect()
            assert await receive(transport, 6) == b"SECOND"
