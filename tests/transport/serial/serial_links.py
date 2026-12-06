"""The far end of a serial link: what a computer sending to the printer sees."""

from __future__ import annotations

import asyncio
import contextlib
import os
import select
from dataclasses import dataclass

import serial

#: Names the two joined ports of a port pair, such as COM10,COM11.
PORT_PAIR_ENV_VAR = "PAPYRIUM_TEST_SERIAL_PORT_PAIR"

#: How long a far end waits for bytes before deciding they are not coming.
TIMEOUT_SECONDS = 2.0


class PtyFarEnd:
    """The master side of a pseudo-terminal pair."""

    def __init__(self, master_fd: int) -> None:
        self._fd = master_fd

    async def send(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            written = await asyncio.to_thread(os.write, self._fd, view)
            view = view[written:]

    def _read(self, seconds: float) -> bytes:
        readable, _, _ = select.select([self._fd], [], [], seconds)
        return os.read(self._fd, 4096) if readable else b""

    async def read(self, seconds: float) -> bytes:
        """Whatever arrives within *seconds*, or nothing."""
        return await asyncio.to_thread(self._read, seconds)

    def modem_lines(self) -> None:
        return None

    def hang_up(self) -> None:
        os.close(self._fd)

    def close(self) -> None:
        pass


class SerialFarEnd:
    """A serial port joined to the transport's own."""

    def __init__(self, port: str) -> None:
        self._serial = serial.Serial(port, 9600, timeout=0, write_timeout=TIMEOUT_SECONDS)
        self._serial.reset_input_buffer()
        self._serial.reset_output_buffer()

    async def send(self, data: bytes) -> None:
        await asyncio.to_thread(self._serial.write, data)

    def _read(self, seconds: float) -> bytes:
        self._serial.timeout = seconds
        try:
            first = self._serial.read(1)
            return first + self._serial.read(self._serial.in_waiting) if first else b""
        finally:
            self._serial.timeout = 0

    async def read(self, seconds: float) -> bytes:
        return await asyncio.to_thread(self._read, seconds)

    def modem_lines(self) -> dict[str, bool]:
        """The transport's DTR and RTS as this end sees them through a null modem."""
        return {"dtr": self._serial.dsr, "rts": self._serial.cts}

    def close(self) -> None:
        self._serial.close()


@dataclass
class SerialLink:
    """A device for the transport to open, and the far end joined to it."""

    device: str
    far_end: PtyFarEnd | SerialFarEnd
    has_modem_lines: bool

    async def receive(self, count: int) -> bytes:
        """Read from the far end until *count* bytes have arrived."""
        received = bytearray()
        deadline = asyncio.get_running_loop().time() + TIMEOUT_SECONDS
        while len(received) < count:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError(f"{bytes(received)!r} of the {count} bytes expected")
            received += await self.far_end.read(remaining)
        return bytes(received)


@contextlib.contextmanager
def pty_link():
    import tty

    master_fd, slave_fd = os.openpty()
    tty.setraw(slave_fd)
    try:
        # slave_fd stays open, so the far end sees no hang-up when the
        # transport closes its own handle on the device.
        yield SerialLink(os.ttyname(slave_fd), PtyFarEnd(master_fd), has_modem_lines=False)
    finally:
        with contextlib.suppress(OSError):
            os.close(master_fd)
        os.close(slave_fd)


@contextlib.contextmanager
def port_pair_link():
    near, far = (port.strip() for port in os.environ[PORT_PAIR_ENV_VAR].split(","))
    far_end = SerialFarEnd(far)
    try:
        yield SerialLink(near, far_end, has_modem_lines=True)
    finally:
        far_end.close()
