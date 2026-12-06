# papyrium.transport.serial

A Papyrium transport that reads a serial line as a 1980s serial printer's
interface did. The line can be:

- a serial port (`/dev/ttyUSB0`, `/dev/cu.usbserial-…`, `COM3`), such as a
  USB adapter joined to a real computer's RS-232 or RS423 port;
- one end of a virtual null-modem pair (socat on Linux and macOS, com0com
  on Windows), with an emulator on the other;
- any pyserial URL, such as `socket://host:port`, or `rfc2217://host:port`
  for a serial server with a real machine's port behind it. Opening an
  `rfc2217://` URL needs pyserial-asyncio 1.0.

```sh
papyrium serve -t serial -T device=/dev/ttyUSB0 --model epson-lx800
```

The settings are those a printer's interface switches made. The defaults
are those of serial printers as they left the factory: 9600 baud, 8 data
bits, no parity, 1 stop bit.

| Option | Default | |
|---|---|---|
| `device` | (required) | the port or URL |
| `baudrate` | 9600 | |
| `bytesize` | 8 | 7 or 8 |
| `parity` | `none` | `none`, `odd` or `even` |
| `stopbits` | 1 | 1 or 2 |
| `busy` | `dtr+xonxoff` | how the sender is shown the printer is busy: `dtr+xonxoff`, `dtr`, `xonxoff` or `none` |
| `high-water` | 2048 | bytes waiting at which the printer shows it is busy |
| `low-water` | 512 | bytes waiting at which it shows it is ready again |
| `reopen-interval` | 1 | seconds between attempts to open a device that is not there |

## Busy

Like the Epson EX-800 and the Brother M-1109, the printer shows it is busy
on DTR and with XON/XOFF together, so a sender watching either one is
paced:

- When `high-water` bytes wait to be read, it drops DTR and RTS and sends
  XOFF.
- When no more than `low-water` bytes wait, it raises them and sends XON.
- When the device is opened, it raises them and sends XON, as the M-1109
  does at power on.

A BBC Micro is paced by DTR, which a serial printer cable takes to the
BBC's CTS. The BBC ignores XON and XOFF. A pseudo-terminal has no modem
lines, so over one only XON/XOFF shows busy, and the transport says so
once. If a sender ignores busy until 64 KiB wait, the transport stops
reading until they are taken, and logs a warning.

## The device coming and going

A device that is not there when the printer starts is waited for. One
that goes away, such as a USB adapter unplugged, is opened again when it
returns. Neither ends a job. On Linux, a name under `/dev/serial/by-id/`
stays the same when an adapter is plugged in again.

Registered as `serial` on the `papyrium.transport` axis. It is built on
pyserial-asyncio, and works with 0.6 or 1.0.
