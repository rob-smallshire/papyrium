"""SerialTransport over pseudo-terminals and, where given, a joined pair of ports."""

import asyncio

import pytest
from serial_links import pty_link

from papyrium.core.conformance import TransportConformance, receive
from papyrium.exception import ConfigurationError
from papyrium.extension import create_extension, namespace_for
from papyrium.transport.serial import SerialTransport
from papyrium.transport.serial import _pyserial_asyncio as shim
from papyrium.transport.serial.pacing import XOFF, XON


class _SerialConnection:
    """A sender on the far end of a serial line, which has no connections to end."""

    def __init__(self, link):
        self._link = link

    async def send(self, data):
        await self._link.far_end.send(data)

    async def disconnect(self):
        pass


class TestSerialConformance(TransportConformance):
    @pytest.fixture(autouse=True)
    def _link(self, serial_link):
        self.link = serial_link

    def make_transport(self):
        return SerialTransport(name="serial", device=self.link.device)

    async def connect(self, transport):
        return _SerialConnection(self.link)


def test_defaults_are_a_1980s_serial_printer_from_the_factory():
    transport = SerialTransport(name="serial", device="COM3")
    assert transport.device == "COM3"
    assert transport.settings == {
        "baudrate": 9600,
        "bytesize": 8,
        "parity": "N",
        "stopbits": 1,
        "xonxoff": False,
        "rtscts": False,
        "dsrdtr": False,
    }
    assert transport.busy == {"dtr", "xonxoff"}


def test_options_from_a_command_line():
    transport = SerialTransport.from_config(
        name="serial",
        config={
            "device": "/dev/ttyUSB0",
            "baudrate": "1200",
            "bytesize": "7",
            "parity": "even",
            "stopbits": "2",
            "busy": "dtr",
        },
    )
    assert transport.settings["baudrate"] == 1200
    assert transport.settings["bytesize"] == 7
    assert transport.settings["parity"] == "E"
    assert transport.settings["stopbits"] == 2
    assert transport.busy == {"dtr"}


def test_is_registered_on_the_transport_axis():
    transport = create_extension("transport", namespace_for("transport"), "serial", device="COM3")
    assert isinstance(transport, SerialTransport)


def test_does_not_listen_on_the_network():
    assert SerialTransport.all_interfaces_options() == {}
    assert SerialTransport(name="serial", device="COM3").endpoints() == ()


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"baudrate": 0},
        {"bytesize": 6},
        {"parity": "mark"},
        {"stopbits": 3},
        {"busy": "rts"},
        {"high_water": 100, "low_water": 100},
    ],
)
def test_refuses_options_it_cannot_honour(options):
    with pytest.raises(ConfigurationError):
        SerialTransport(name="serial", **({"device": "COM3"} | options if options else {}))


def test_refuses_rfc2217_with_pyserial_asyncio_0_6(monkeypatch):
    async def create_06(loop, protocol_factory, url, **settings):
        raise AssertionError("not reached")

    monkeypatch.setattr(shim.serial_asyncio, "create_serial_connection", create_06)
    with pytest.raises(ConfigurationError, match="1.0"):
        SerialTransport(name="serial", device="rfc2217://serialbox:4001")


async def test_says_it_is_ready_when_opened(serial_link):
    async with SerialTransport(name="serial", device=serial_link.device):
        assert await serial_link.receive(1) == XON
        if serial_link.has_modem_lines:
            assert serial_link.far_end.modem_lines() == {"dtr": True, "rts": True}


async def test_shows_busy_while_bytes_wait_and_ready_once_they_are_read(serial_link):
    transport = SerialTransport(
        name="serial", device=serial_link.device, high_water=100, low_water=20
    )
    async with transport:
        assert await serial_link.receive(1) == XON
        await serial_link.far_end.send(bytes(150))
        assert await serial_link.receive(1) == XOFF
        if serial_link.has_modem_lines:
            assert serial_link.far_end.modem_lines() == {"dtr": False, "rts": False}
        assert await receive(transport, 150) == bytes(150)
        assert await serial_link.receive(1) == XON
        if serial_link.has_modem_lines:
            assert serial_link.far_end.modem_lines() == {"dtr": True, "rts": True}


async def test_busy_none_sends_nothing(serial_link):
    transport = SerialTransport(
        name="serial", device=serial_link.device, busy="none", high_water=100, low_water=20
    )
    async with transport:
        await serial_link.far_end.send(bytes(150))
        assert await receive(transport, 150) == bytes(150)
        assert await serial_link.far_end.read(0.1) == b""


async def test_a_device_that_is_not_there_yet_is_waited_for(tmp_path, pty, caplog):
    device_filepath = tmp_path / "printer"
    transport = SerialTransport(name="serial", device=str(device_filepath), reopen_interval=0.02)
    async with transport:
        await asyncio.sleep(0.1)
        device_filepath.symlink_to(pty.device)
        assert await pty.receive(1) == XON
        await pty.far_end.send(b"LATE")
        assert await receive(transport, 4) == b"LATE"
    failures = [r for r in caplog.records if "cannot open" in r.getMessage()]
    assert len(failures) == 1


async def test_a_device_that_goes_away_is_opened_again_when_it_returns(tmp_path, pty):
    device_filepath = tmp_path / "printer"
    device_filepath.symlink_to(pty.device)
    transport = SerialTransport(name="serial", device=str(device_filepath), reopen_interval=0.02)
    async with transport:
        assert await pty.receive(1) == XON
        await pty.far_end.send(b"ONE")
        assert await receive(transport, 3) == b"ONE"
        with pty_link() as returned:
            # The device's name leads to its returned self before the old
            # one goes, so the transport never reopens a device that has
            # hung up, which Linux would let it open.
            replacement_filepath = tmp_path / "replacement"
            replacement_filepath.symlink_to(returned.device)
            replacement_filepath.replace(device_filepath)
            pty.far_end.hang_up()
            assert await returned.receive(1) == XON
            await returned.far_end.send(b"TWO")
            assert await receive(transport, 3) == b"TWO"
