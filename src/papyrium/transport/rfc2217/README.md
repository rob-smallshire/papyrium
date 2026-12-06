# papyrium.transport.rfc2217

A Papyrium transport that is an RFC 2217 server: a serial printer's
input, reached over the network. RFC 2217 carries a serial line over
Telnet, with its settings and modem lines. Here the printer is the serial
port that senders reach. A sender is an RFC 2217 client, such as an
emulator's serial port bridged to the network (Beebium's
`rfc2217-client-serial`), a com0com and hub4com bridge on Windows, or
pyserial's `rfc2217://` URL.

```sh
papyrium serve -t rfc2217 -T host= -T port=2217 --model epson-lx800
```

To reach a serial server that has a real computer's port behind it, the
other way round, use the serial transport with
`-T device=rfc2217://host:port`.

| Option | Default | |
|---|---|---|
| `host` | `localhost` | empty for every interface |
| `port` | 2217 | no port is registered for RFC 2217, so the default is named after it; 0 picks a free one |
| `busy` | `dtr+xonxoff` | how the sender is shown the printer is busy: `dtr+xonxoff`, `dtr`, `xonxoff` or `none` |
| `high-water` | 2048 | bytes waiting at which the printer shows it is busy |
| `low-water` | 512 | bytes waiting at which it shows it is ready again |

The settings a sender asks for (baud rate, framing, flow control) are
accepted and logged. Bytes, not bits, cross the connection, so the
settings change nothing.

The printer shows it is busy as the serial transport does. Once
`high-water` bytes wait to be read, it sends XOFF and reports CTS, DSR and
DCD dropped, which is how a serial printer dropping DTR and RTS is seen
through a null modem. Once no more than `low-water` wait, it sends XON and
reports them raised. TCP's own flow control stands behind them.

A sender that speaks no Telnet is read as it is, except for byte 255,
which Telnet reserves. Use the raw TCP transport for such a sender.

One connection is read at a time, and a later one waits its turn. A
sender that vanishes without closing is dropped once it stops answering
TCP keepalive checks. A disconnect does not end a job. The printer cannot
be advertised on the network yet, because no DNS-SD service type for
RFC 2217 is settled, so `serve --advertise` refuses it.

The Telnet and RFC 2217 negotiation is pyserial's own server side
(`serial.rfc2217.PortManager`).

Registered as `rfc2217` on the `papyrium.transport` axis.
