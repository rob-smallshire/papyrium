"""A sender that vanishes mid-connection gives up the printer to the next.

The raw TCP transport reads one connection at a time. A sender whose power
or network is lost never closes its connection, so without TCP keepalive
the printer would wait on it for good and every later sender queue behind
it. Here a real network cut does that to a sender, between containers, and
the next sender must get its bytes printed within the keepalive time.

Not part of the default suite: it needs Docker, and fetches Python images
and Papyrium's dependencies. Run from the repository root with::

    uv run pytest integration/keepalive
"""

from __future__ import annotations

import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from papyrium.transport.raw_tcp import (
    KEEPALIVE_IDLE_SECONDS,
    KEEPALIVE_INTERVAL_SECONDS,
    KEEPALIVE_PROBES,
)

REPO_DIRPATH = Path(__file__).resolve().parents[2]
IMAGE = "python:3.13-slim"

#: How long the printer may take to give up on the vanished sender, with
#: some slack for the second sender to connect and its bytes to be written.
KEEPALIVE_SECONDS = KEEPALIVE_IDLE_SECONDS + KEEPALIVE_INTERVAL_SECONDS * KEEPALIVE_PROBES
DEADLINE_SECONDS = KEEPALIVE_SECONDS + 20

#: A sender that sends its text, then stays connected and silent.
SENDER = """
import socket, sys, time
sock = socket.create_connection(("printer", 9100))
sock.sendall(sys.argv[1].encode())
time.sleep(3600)
"""


def _docker(*arguments: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", *arguments], capture_output=True, text=True, check=check, timeout=600
    )


def _docker_works() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not _docker_works(), reason="needs a running Docker")


@pytest.fixture
def network(tmp_path):
    """A Docker network of its own, and the names of the containers on it, removed after."""
    name = f"papyrium-keepalive-{uuid.uuid4().hex[:8]}"
    _docker("network", "create", name)
    containers: list[str] = []
    yield name, containers
    for container in containers:
        _docker("rm", "-f", container, check=False)
    _docker("network", "rm", name, check=False)


@pytest.fixture
def wheel_dirpath(tmp_path):
    """A wheel of Papyrium as it is in this checkout."""
    dirpath = tmp_path / "wheel"
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(dirpath)],
        cwd=REPO_DIRPATH,
        capture_output=True,
        check=True,
    )
    return dirpath


def _start_printer(network_name, containers, wheel_dirpath) -> str:
    name = f"{network_name}-printer"
    containers.append(name)
    _docker(
        "run",
        "-d",
        "--name",
        name,
        "--network",
        network_name,
        "--network-alias",
        "printer",
        "-v",
        f"{wheel_dirpath}:/wheel:ro",
        IMAGE,
        "sh",
        "-c",
        "pip install -q /wheel/*.whl && papyrium serve -T host= --output-dir /jobs",
    )
    deadline = time.monotonic() + 300
    while "listening for raw TCP" not in _docker("logs", name).stderr:
        if time.monotonic() > deadline:
            raise AssertionError(f"the printer did not start:\n{_docker('logs', name).stderr}")
        time.sleep(1)
    return name


def _start_sender(network_name, containers, text) -> str:
    name = f"{network_name}-{text.lower()}"
    containers.append(name)
    _docker(
        "run", "-d", "--name", name, "--network", network_name, IMAGE, "python", "-c", SENDER, text
    )
    return name


def _capture(printer) -> str:
    result = _docker("exec", printer, "sh", "-c", "cat /jobs/job-*/capture.prn", check=False)
    return result.stdout


def _wait_for(condition, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(1)
    return False


def test_a_sender_cut_off_mid_connection_gives_up_the_printer(network, wheel_dirpath):
    network_name, containers = network
    printer = _start_printer(network_name, containers, wheel_dirpath)

    first = _start_sender(network_name, containers, "FIRST")
    assert _wait_for(lambda: "FIRST" in _capture(printer), 60)
    # Keepalive's idle time runs from the connection's last data.
    last_data = time.monotonic()

    # The next sender connects and waits its turn, as the bridge's next
    # connection would; started first, it cannot be given the first's address
    # and answer for it.
    _start_sender(network_name, containers, "SECOND")
    assert not _wait_for(lambda: "SECOND" in _capture(printer), 3)
    # The first sender's network goes, as when a bridge loses power or WiFi:
    # its connection is never closed, and nothing answers for it.
    _docker("network", "disconnect", network_name, first)

    assert _wait_for(lambda: "SECOND" in _capture(printer), DEADLINE_SECONDS), (
        f"the second sender was still waiting after {DEADLINE_SECONDS} s:\n"
        + _docker("logs", printer).stderr
    )
    freed_seconds = time.monotonic() - last_data
    assert _capture(printer).index("FIRST") < _capture(printer).index("SECOND")
    log = _docker("logs", printer).stderr
    print(f"\nfreed {freed_seconds:.1f} s after the last data\n{log}")
    # Dropped because the keepalive checks went unanswered, not sooner.
    assert "timed out" in log or "No route to host" in log, log
    assert freed_seconds > KEEPALIVE_IDLE_SECONDS, "freed before any keepalive check was due"
