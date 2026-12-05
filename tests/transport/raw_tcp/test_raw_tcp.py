"""RawTcpTransport over real loopback sockets."""

import asyncio

from papyrium.core.conformance import QUIET_SECONDS, TransportConformance, receive
from papyrium.extension import create_extension, namespace_for
from papyrium.transport.raw_tcp import RawTcpTransport


class _TcpConnection:
    def __init__(self, reader, writer):
        self._reader = reader
        self._writer = writer

    async def send(self, data):
        self._writer.write(data)
        await self._writer.drain()

    async def disconnect(self):
        self._writer.close()
        await self._writer.wait_closed()


async def _connect(transport):
    reader, writer = await asyncio.open_connection("127.0.0.1", transport.port)
    return _TcpConnection(reader, writer)


def _make_transport():
    return RawTcpTransport(name="raw-tcp", host="127.0.0.1", port=0)


class TestRawTcpConformance(TransportConformance):
    def make_transport(self):
        return _make_transport()

    async def connect(self, transport):
        return await _connect(transport)


def test_defaults_to_port_9100():
    assert RawTcpTransport(name="raw-tcp").port == 9100


def test_is_registered_on_the_transport_axis():
    transport = create_extension("transport", namespace_for("transport"), "raw-tcp")
    assert isinstance(transport, RawTcpTransport)


async def test_port_zero_reports_the_bound_port():
    async with _make_transport() as transport:
        assert transport.port > 0


async def test_a_second_connection_waits_for_the_first_to_end():
    async with _make_transport() as transport:
        first = await _connect(transport)
        await first.send(b"FIRST")
        assert await receive(transport, 5) == b"FIRST"
        second = await _connect(transport)
        await second.send(b"SECOND")
        try:
            await asyncio.wait_for(anext(aiter(transport)), QUIET_SECONDS)
        except TimeoutError:
            pass
        else:
            raise AssertionError("second connection was read while the first was open")
        await first.send(b"MORE")
        await first.disconnect()
        assert await receive(transport, 10) == b"MORESECOND"
        await second.disconnect()


async def test_close_drops_open_connections():
    transport = _make_transport()
    async with transport:
        connection = await _connect(transport)
        await connection.send(b"X")
        assert await receive(transport, 1) == b"X"
    assert await asyncio.wait_for(connection._reader.read(), 1.0) == b""


def test_has_no_endpoint_until_open():
    assert _make_transport().endpoints() == ()


async def test_reports_its_endpoint_once_open():
    async with _make_transport() as transport:
        (endpoint,) = transport.endpoints()
        assert endpoint.protocol == "appsocket"
        assert endpoint.port == transport.port
        assert endpoint.addresses == ("127.0.0.1",)
        assert endpoint.local_only


def test_listens_on_every_interface_given_an_empty_host():
    assert RawTcpTransport.all_interfaces_options() == {"host": ""}


def test_describes_listening_on_every_interface():
    from papyrium.transport.raw_tcp import _listening_place

    assert _listening_place("", 9100) == "every interface, port 9100"
    assert _listening_place("127.0.0.1", 9100) == "127.0.0.1:9100"


# --- A sender that vanishes without closing ---


def test_keep_alive_has_the_kernel_check_an_idle_connection():
    import socket

    from papyrium.transport import raw_tcp

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        raw_tcp._keep_alive(sock)
        assert sock.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE) != 0
        idle_option = getattr(socket, "TCP_KEEPIDLE", None) or getattr(
            socket, "TCP_KEEPALIVE", None
        )
        timing = [
            (idle_option, raw_tcp.KEEPALIVE_IDLE_SECONDS),
            (getattr(socket, "TCP_KEEPINTVL", None), raw_tcp.KEEPALIVE_INTERVAL_SECONDS),
            (getattr(socket, "TCP_KEEPCNT", None), raw_tcp.KEEPALIVE_PROBES),
        ]
        for option, value in timing:
            if option is not None:
                assert sock.getsockopt(socket.IPPROTO_TCP, option) == value


async def test_every_connection_is_kept_alive(monkeypatch):
    from papyrium.transport import raw_tcp

    kept_alive = []
    monkeypatch.setattr(raw_tcp, "_keep_alive", kept_alive.append)
    async with _make_transport() as transport:
        connection = await _connect(transport)
        await connection.send(b"X")
        assert await receive(transport, 1) == b"X"
        await connection.disconnect()
    assert len(kept_alive) == 1


async def test_a_connection_dropped_for_silence_passes_the_turn_on(caplog):
    # A keepalive that goes unanswered fails the read with ETIMEDOUT.
    class _VanishedSender:
        async def read(self, size):
            raise TimeoutError(60, "Operation timed out")

    transport = _make_transport()
    await transport._pump(_VanishedSender(), ("192.0.2.1", 4000))
    assert "connection from ('192.0.2.1', 4000) failed" in caplog.text


async def test_closing_a_connection_dropped_for_silence_raises_nothing():
    import socket

    class _VanishedSender:
        async def read(self, size):
            raise TimeoutError(60, "Operation timed out")

    class _Writer:
        def __init__(self, sock):
            self._sock = sock

        def get_extra_info(self, name):
            return {"peername": ("192.0.2.1", 4000), "socket": self._sock}[name]

        def close(self):
            pass

        async def wait_closed(self):
            # A closed transport gives back the error it failed with.
            raise TimeoutError(60, "Operation timed out")

    transport = _make_transport()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        await transport._handle(_VanishedSender(), _Writer(sock))
