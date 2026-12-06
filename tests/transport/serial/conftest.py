"""Pytest bootstrap for these tests, and the serial links they run over.

Under pytest's importlib mode (required for PEP 420 namespace packages)
neither the package's own ``tests`` directory nor the workspace root is
auto-injected into ``sys.path``. Inserting both here lets tests import
shared helpers.
"""

import contextlib
import os
import sys
from pathlib import Path

import pytest

_TESTS_DIRPATH = Path(__file__).parent
_WORKSPACE_ROOT_DIRPATH = next(p for p in _TESTS_DIRPATH.parents if (p / "pyproject.toml").exists())
for _path in (_TESTS_DIRPATH, _WORKSPACE_ROOT_DIRPATH):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from serial_links import PtyFarEnd, SerialFarEnd, SerialLink  # noqa: E402

# Serial links stand for host capabilities, not platforms, as in
# pyserial-asyncio's own tests. A test needing a capability this host lacks
# is skipped, unless the capability is listed in
# PAPYRIUM_REQUIRE_SERIAL_CAPABILITIES (comma separated), when it fails, so
# that CI cannot pass by quietly skipping.
#
#   pty        A pseudo-terminal pair (Linux, macOS). It has no modem lines.
#   port-pair  Two serial ports joined to each other: a com0com pair on
#              Windows, or two adapters and a null-modem cable. Name them in
#              PAPYRIUM_TEST_SERIAL_PORT_PAIR, such as COM10,COM11; the
#              transport opens the first.
REQUIRE_CAPABILITIES_ENV_VAR = "PAPYRIUM_REQUIRE_SERIAL_CAPABILITIES"
PORT_PAIR_ENV_VAR = "PAPYRIUM_TEST_SERIAL_PORT_PAIR"
CAPABILITIES = ("pty", "port-pair")


def _required_capabilities():
    value = os.environ.get(REQUIRE_CAPABILITIES_ENV_VAR, "")
    required = {name.strip() for name in value.split(",") if name.strip()}
    unknown = required - set(CAPABILITIES)
    if unknown:
        raise pytest.UsageError(
            f"{REQUIRE_CAPABILITIES_ENV_VAR} names unknown capabilities {sorted(unknown)}; "
            f"known: {', '.join(CAPABILITIES)}"
        )
    return required


def _unavailable_reason(name):
    if name == "pty":
        return None if hasattr(os, "openpty") else "this host has no pseudo-terminals"
    if not os.environ.get(PORT_PAIR_ENV_VAR):
        return f"no serial port pair given in {PORT_PAIR_ENV_VAR}"
    return None


def require_capability(name):
    reason = _unavailable_reason(name)
    if reason is None:
        return
    if name in _required_capabilities():
        pytest.fail(f"required serial capability {name!r} is unavailable: {reason}")
    pytest.skip(f"serial capability {name!r} unavailable: {reason}")


def pytest_report_header(config):
    available = [name for name in CAPABILITIES if _unavailable_reason(name) is None]
    required = sorted(_required_capabilities())
    return [
        f"serial capabilities: {', '.join(available) or 'none'}"
        f" (required: {', '.join(required) or 'none'})"
    ]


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


@pytest.fixture(params=CAPABILITIES)
def serial_link(request):
    """A serial device for the transport, with its far end, over each available link."""
    require_capability(request.param)
    with pty_link() if request.param == "pty" else port_pair_link() as link:
        yield link


@pytest.fixture
def pty():
    """A pseudo-terminal link, for what only a pseudo-terminal can show."""
    require_capability("pty")
    with pty_link() as link:
        yield link


@pytest.fixture
def port_pair():
    """A port-pair link, for what needs modem lines."""
    require_capability("port-pair")
    with port_pair_link() as link:
        yield link
