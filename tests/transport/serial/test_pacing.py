"""Pacing: how the serial transport shows a sender that the printer is busy."""

import pytest

from papyrium.exception import ConfigurationError
from papyrium.transport.serial.pacing import XOFF, XON, PacedInput, Pacing, parse_busy


class _Line:
    """Records what pacing does to the line."""

    def __init__(self, *, has_modem_lines=True):
        self.has_modem_lines = has_modem_lines
        self.events = []

    def set_ready_lines(self, ready):
        self.events.append(("lines", ready))
        return self.has_modem_lines

    def send(self, data):
        self.events.append(("send", data))


def _pacing(busy="dtr+xonxoff", *, line=None):
    line = line or _Line()
    return Pacing(line, busy=parse_busy(busy), high_water=100, low_water=20), line


@pytest.mark.parametrize(
    ("text", "signals"),
    [
        ("dtr+xonxoff", {"dtr", "xonxoff"}),
        ("xonxoff+dtr", {"dtr", "xonxoff"}),
        ("dtr", {"dtr"}),
        ("xonxoff", {"xonxoff"}),
        ("none", set()),
        (" DTR + XonXoff ", {"dtr", "xonxoff"}),
    ],
)
def test_parse_busy(text, signals):
    assert parse_busy(text) == signals


@pytest.mark.parametrize("text", ["", "rts", "dtr+rts", "none+dtr", "dtr+dtr"])
def test_parse_busy_refuses_what_it_does_not_know(text):
    with pytest.raises(ConfigurationError):
        parse_busy(text)


def test_ready_raises_the_lines_and_sends_xon():
    # The M-1109 sends XON at power on when it is ready to receive.
    pacing, line = _pacing()
    pacing.start()
    assert line.events == [("lines", True), ("send", XON)]


def test_at_the_high_water_mark_it_drops_the_lines_and_sends_xoff():
    pacing, line = _pacing()
    pacing.start()
    line.events.clear()
    pacing.waiting(99)
    assert line.events == []
    pacing.waiting(100)
    assert line.events == [("lines", False), ("send", XOFF)]
    assert pacing.busy


def test_busy_is_shown_once_while_bytes_keep_coming():
    pacing, line = _pacing()
    pacing.start()
    line.events.clear()
    for count in (100, 150, 60, 21):
        pacing.waiting(count)
    assert line.events == [("lines", False), ("send", XOFF)]


def test_at_the_low_water_mark_it_raises_the_lines_and_sends_xon():
    pacing, line = _pacing()
    pacing.start()
    pacing.waiting(100)
    line.events.clear()
    pacing.waiting(20)
    assert line.events == [("lines", True), ("send", XON)]
    assert not pacing.busy


def test_dtr_alone_sends_no_xon_or_xoff():
    pacing, line = _pacing("dtr")
    pacing.start()
    pacing.waiting(100)
    pacing.waiting(0)
    assert line.events == [("lines", True), ("lines", False), ("lines", True)]


def test_xonxoff_alone_leaves_the_lines_raised():
    pacing, line = _pacing("xonxoff")
    pacing.start()
    pacing.waiting(100)
    pacing.waiting(0)
    assert line.events == [("lines", True), ("send", XON), ("send", XOFF), ("send", XON)]


def test_none_only_raises_the_lines():
    pacing, line = _pacing("none")
    pacing.start()
    pacing.waiting(100)
    pacing.waiting(0)
    assert line.events == [("lines", True)]


def test_a_line_without_modem_lines_is_reported_once(caplog):
    pacing, line = _pacing(line=_Line(has_modem_lines=False))
    with caplog.at_level("INFO"):
        pacing.start()
        pacing.waiting(100)
        pacing.waiting(0)
    reports = [r for r in caplog.records if "no modem lines" in r.getMessage()]
    assert len(reports) == 1
    assert ("send", XOFF) in line.events


def test_start_again_after_a_reopen_shows_ready_afresh():
    pacing, line = _pacing()
    pacing.start()
    pacing.waiting(100)
    line.events.clear()
    pacing.start()
    assert line.events == [("lines", True), ("send", XON)]
    assert not pacing.busy


def test_the_marks_must_be_ordered():
    with pytest.raises(ValueError):
        Pacing(_Line(), busy=parse_busy("dtr"), high_water=20, low_water=20)


class _PausableLine(_Line):
    def pause_reading(self):
        self.events.append(("pause", None))

    def resume_reading(self):
        self.events.append(("resume", None))


async def _take(paced_input, count):
    taken = bytearray()
    chunks = aiter(paced_input)
    while len(taken) < count:
        taken += await anext(chunks)
    return bytes(taken)


async def test_paced_input_hands_on_what_is_received_in_order():
    paced_input = PacedInput(
        _PausableLine(), busy=parse_busy("dtr+xonxoff"), high_water=100, low_water=20
    )
    paced_input.open()
    try:
        paced_input.receive(b"ONE")
        paced_input.receive(b"TWO")
        assert await _take(paced_input, 6) == b"ONETWO"
    finally:
        await paced_input.close()


async def test_paced_input_shows_busy_until_what_waits_is_taken():
    line = _PausableLine()
    paced_input = PacedInput(line, busy=parse_busy("xonxoff"), high_water=100, low_water=20)
    paced_input.open()
    try:
        paced_input.line_opened()
        paced_input.receive(bytes(150))
        assert line.events[-1] == ("send", XOFF)
        await _take(paced_input, 150)
        assert line.events[-1] == ("send", XON)
    finally:
        await paced_input.close()


async def test_paced_input_stops_reading_from_a_sender_that_ignores_busy(caplog):
    line = _PausableLine()
    paced_input = PacedInput(
        line, busy=parse_busy("none"), high_water=100, low_water=20, stop_reading=1000
    )
    paced_input.open()
    try:
        paced_input.receive(bytes(999))
        assert ("pause", None) not in line.events
        paced_input.receive(bytes(1))
        assert line.events.count(("pause", None)) == 1
        assert "has not stopped" in caplog.text
        paced_input.receive(bytes(1))
        assert line.events.count(("pause", None)) == 1
        await _take(paced_input, 1001)
        assert line.events[-1] == ("resume", None)
    finally:
        await paced_input.close()


async def test_a_line_opened_while_reading_is_stopped_is_paused_at_once():
    line = _PausableLine()
    paced_input = PacedInput(
        line, busy=parse_busy("none"), high_water=100, low_water=20, stop_reading=1000
    )
    paced_input.open()
    try:
        paced_input.receive(bytes(1000))
        line.events.clear()
        paced_input.line_opened()
        assert line.events[0] == ("pause", None)
    finally:
        await paced_input.close()


async def test_iteration_ends_after_close():
    paced_input = PacedInput(_PausableLine(), busy=parse_busy("none"), high_water=100, low_water=20)
    paced_input.open()
    await paced_input.close()
    assert [chunk async for chunk in paced_input] == []
