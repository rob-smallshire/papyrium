"""The one place the serial transport meets pyserial-asyncio, 0.6 or 1.0.

pyserial-asyncio 0.6, the release on PyPI, passes the event loop to
``create_serial_connection`` and cannot open ``rfc2217://`` URLs; 1.0
takes no loop and opens them. Their transports otherwise share what the
serial transport uses: ``write``, ``pause_reading``, ``resume_reading``,
``abort`` and, for a serial device, the pyserial port as ``serial``.
0.6's ``is_reading`` raises NotImplementedError, so it is never called,
and 0.6 waits on the event loop for the port's output to drain even when
aborting, so output is discarded first (see :func:`abort`).
"""

from __future__ import annotations

import asyncio
import errno
import inspect
import logging
from collections.abc import Awaitable, Callable
from importlib.metadata import PackageNotFoundError, version
from typing import Any

import serial_asyncio

logger = logging.getLogger(__name__)

__all__ = [
    "abort",
    "create_serial_connection",
    "set_ready_lines",
    "takes_loop",
    "unsupported_reason",
]

#: The errors a device without modem lines, such as a pseudo-terminal, gives.
_NO_MODEM_LINES_ERRNOS = frozenset({errno.ENOTTY, errno.EINVAL})


def _port_errors() -> tuple[type[BaseException], ...]:
    """What pyserial raises from a device that fails: OSError, and termios.error,
    which is not one, where the system has termios."""
    try:
        import termios
    except ImportError:
        return (OSError,)
    return (OSError, termios.error)


_PORT_ERRORS = _port_errors()


def takes_loop(create: Callable[..., Any]) -> bool:
    """Whether *create* is 0.6's ``create_serial_connection``, which takes the loop."""
    return "loop" in inspect.signature(create).parameters


def unsupported_reason(url: str, *, create: Callable[..., Any] | None = None) -> str | None:
    """Why the installed pyserial-asyncio cannot open *url*, or None if it can."""
    create = create or serial_asyncio.create_serial_connection
    if takes_loop(create) and url.lower().startswith("rfc2217://"):
        return (
            f"opening an rfc2217:// device needs pyserial-asyncio 1.0 or later, "
            f"not {_installed_version()}"
        )
    return None


async def create_serial_connection(
    protocol_factory: Callable[[], asyncio.Protocol],
    url: str,
    *,
    create: Callable[..., Awaitable[tuple[asyncio.Transport, asyncio.Protocol]]] | None = None,
    **settings: Any,
) -> tuple[asyncio.Transport, asyncio.Protocol]:
    """Open *url* with pyserial *settings*, calling *protocol_factory*'s protocol."""
    create = create or serial_asyncio.create_serial_connection
    if takes_loop(create):
        return await create(asyncio.get_running_loop(), protocol_factory, url, **settings)
    return await create(protocol_factory, url, **settings)


def set_ready_lines(transport: asyncio.BaseTransport, ready: bool) -> bool:
    """Raise DTR and RTS if *ready*, else drop them; False if the line has none.

    A pseudo-terminal has no modem lines, and nor has the socket transport
    pyserial-asyncio 1.0 gives for ``socket://``.
    """
    port = getattr(transport, "serial", None)
    if port is None:
        return False
    try:
        port.dtr = ready
        port.rts = ready
    except OSError as error:
        if error.errno in _NO_MODEM_LINES_ERRNOS:
            return False
        raise
    return True


def _installed_version() -> str:
    try:
        return version("pyserial-asyncio")
    except PackageNotFoundError:
        return "the version installed"


def abort(transport: asyncio.BaseTransport) -> None:
    """Close *transport* at once, discarding output not yet sent.

    pyserial-asyncio 0.6 waits, on the event loop, for the port's output
    to drain before closing it, even when aborting, so output the far end
    never takes, as a pseudo-terminal's master that is not read, would
    hang it; the port's output is discarded first.
    """
    port = getattr(transport, "serial", None)
    if port is not None:
        try:
            port.reset_output_buffer()
        except _PORT_ERRORS as error:
            # A device that has gone, as a USB adapter unplugged, has no
            # output to discard; it is aborted all the same.
            logger.warning("cannot discard output not yet sent on %s: %s", port.port, error)
    transport.abort()
