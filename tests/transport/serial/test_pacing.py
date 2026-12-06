"""Pacing: how the serial transport shows a sender that the printer is busy."""

import pytest

from papyrium.exception import ConfigurationError
from papyrium.transport.serial.pacing import XOFF, XON, Pacing, parse_busy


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
