"""The shim over pyserial-asyncio 0.6 and 1.0."""

import asyncio
import errno

import pytest

from papyrium.transport.serial import _pyserial_asyncio as shim


async def _create_06(loop, protocol_factory, url, **settings):
    return ("0.6", loop, url, settings)


async def _create_10(protocol_factory, url, *args, **settings):
    return ("1.0", url, settings)


def test_takes_loop_tells_the_conventions_apart():
    assert shim.takes_loop(_create_06)
    assert not shim.takes_loop(_create_10)


async def test_the_0_6_convention_is_given_the_running_loop():
    result = await shim.create_serial_connection(object, "COM3", baudrate=9600, create=_create_06)
    assert result == ("0.6", asyncio.get_running_loop(), "COM3", {"baudrate": 9600})


async def test_the_1_0_convention_is_given_no_loop():
    result = await shim.create_serial_connection(object, "COM3", baudrate=9600, create=_create_10)
    assert result == ("1.0", "COM3", {"baudrate": 9600})


@pytest.mark.parametrize("url", ["rfc2217://host:4001", "RFC2217://host:4001"])
def test_0_6_cannot_open_rfc2217(url):
    assert "1.0" in shim.unsupported_reason(url, create=_create_06)
    assert shim.unsupported_reason(url, create=_create_10) is None


@pytest.mark.parametrize("url", ["/dev/ttyUSB0", "COM3", "socket://host:4001"])
def test_0_6_opens_devices_and_sockets(url):
    assert shim.unsupported_reason(url, create=_create_06) is None


class _Port:
    def __init__(self, error=None):
        self.error = error
        self.dtr = self.rts = None

    def __setattr__(self, name, value):
        if name in ("dtr", "rts") and value is not None and self.error is not None:
            raise self.error
        super().__setattr__(name, value)


class _Transport:
    def __init__(self, port):
        self.serial = port


def test_set_ready_lines_sets_dtr_and_rts():
    port = _Port()
    assert shim.set_ready_lines(_Transport(port), False)
    assert (port.dtr, port.rts) == (False, False)
    assert shim.set_ready_lines(_Transport(port), True)
    assert (port.dtr, port.rts) == (True, True)


@pytest.mark.parametrize("code", [errno.ENOTTY, errno.EINVAL])
def test_a_device_without_modem_lines_has_none_to_set(code):
    assert not shim.set_ready_lines(_Transport(_Port(OSError(code, "no"))), True)


def test_a_transport_without_a_serial_port_has_none_to_set():
    # pyserial-asyncio 1.0 opens socket:// as a plain asyncio socket transport.
    assert not shim.set_ready_lines(object(), True)


def test_other_failures_to_set_the_lines_are_raised():
    with pytest.raises(OSError):
        shim.set_ready_lines(_Transport(_Port(OSError(errno.EIO, "gone"))), True)


async def test_opens_a_real_device_with_the_installed_version(serial_link):
    received = asyncio.Queue()
    lost = asyncio.get_running_loop().create_future()

    class Protocol(asyncio.Protocol):
        def data_received(self, data):
            received.put_nowait(data)

        def connection_lost(self, exc):
            lost.set_result(exc)

    transport, _ = await shim.create_serial_connection(Protocol, serial_link.device, baudrate=9600)
    try:
        await serial_link.far_end.send(b"HELLO")
        assert await asyncio.wait_for(received.get(), 2) == b"HELLO"
        transport.write(b"\x13")
        assert await serial_link.receive(1) == b"\x13"
        assert shim.set_ready_lines(transport, True) is serial_link.has_modem_lines
    finally:
        # Windows opens a port exclusively, so the next test needs it closed.
        shim.abort(transport)
        assert await asyncio.wait_for(lost, 2) is None


class _AbortablePort:
    def __init__(self, events):
        self.port = "COM3"
        self._events = events

    def reset_output_buffer(self):
        self._events.append("discarded")


class _AbortableTransport:
    def __init__(self, port=None):
        self.events = []
        if port is not None:
            self.serial = port(self.events)

    def abort(self):
        self.events.append("aborted")


def test_abort_discards_output_before_aborting():
    # 0.6 drains the port's output on the event loop even when aborting.
    transport = _AbortableTransport(_AbortablePort)
    shim.abort(transport)
    assert transport.events == ["discarded", "aborted"]


def test_abort_without_a_serial_port_only_aborts():
    transport = _AbortableTransport()
    shim.abort(transport)
    assert transport.events == ["aborted"]


class _GonePort:
    port = "/dev/ttyUSB0"

    def __init__(self, error):
        self._error = error

    def reset_output_buffer(self):
        raise self._error


def _port_errors():
    errors = [OSError(5, "Input/output error")]
    try:
        import termios
    except ImportError:
        return errors
    # pyserial lets termios.error, which is not an OSError, out of a
    # device that has gone.
    return [*errors, termios.error(5, "Input/output error")]


@pytest.mark.parametrize("error", _port_errors())
def test_abort_aborts_a_device_that_has_gone(error, caplog):
    transport = _AbortableTransport()
    transport.serial = _GonePort(error)
    shim.abort(transport)
    assert transport.events == ["aborted"]
    assert "cannot discard" in caplog.text
