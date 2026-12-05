# papyrium.transport.raw_tcp

A Papyrium transport that listens for raw TCP connections, by default on
port 9100 (the JetDirect or AppSocket convention), and delivers the
unframed bytes that arrive as a printer's input. It stands in for a
parallel cable: flow control is TCP's own, and a disconnect does not end a
job. One connection is served at a time; later connections wait their
turn. A sender that vanishes without closing its connection, its power or
network lost, is found out by TCP keepalive and dropped within half a
minute of falling silent, so it cannot hold the printer's one input for
good; a sender that is there but quiet answers the checks and keeps its
turn.

Registered as `raw-tcp` on the `papyrium.transport` axis.
