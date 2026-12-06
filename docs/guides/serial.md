# Printing over a serial line

A computer prints to a serial printer one bit at a time over a serial
cable, where a parallel printer takes a byte at a time. Papyrium can be
that serial printer. A sender reaches it in one of these ways:

| The sender is | Transport | |
|---|---|---|
| a real computer joined to this one by a serial cable, through a USB serial adapter | `serial` | [A real BBC Micro](#a-real-bbc-micro-through-a-usb-serial-adapter) |
| a device that appears on this one as a USB serial port | `serial` | [A USB serial device](#a-usb-serial-device) |
| an emulator, through a virtual null-modem cable on this machine | `serial` | [An emulator on a virtual cable](#an-emulator-on-a-virtual-cable) |
| a serial server on the network with a real computer's port behind it | `serial`, connecting out | [A serial server](#a-serial-server-on-the-network) |
| an emulator or bridge that is an RFC 2217 client | `rfc2217`, listening | [RFC 2217](#rfc-2217) |
| anything that sends plain bytes over TCP | `raw-tcp`, the default | MAME's RS423, in [mame.md](mame.md) |

Both transports act as a serial printer of the 1980s did, and the
options for that are the same for both.

## What the printer does

**Its settings** are those a printer's interface switches made. They
default to the factory settings of the serial printers Papyrium models:
9600 baud, 8 data bits, no parity, 1 stop bit (8N1). With the `serial`
transport they must match the sender's. With `rfc2217` the sender's
settings travel with the bytes.

**When it is busy**, it tells the sender to wait, as the Epson EX-800 and
Brother M-1109 did, in two ways at once:

- When 2048 bytes are waiting to be read (`high-water`), it drops DTR and
  RTS and sends XOFF (byte 19).
- When no more than 512 are waiting (`low-water`), it raises them and
  sends XON (byte 17). It also sends XON when it opens the line.

A sender that watches either one is paced. A BBC Micro watches its CTS
input, which a serial printer cable joins to the printer's DTR; it pays
no attention to XON and XOFF. `-T busy=` chooses which the printer uses:
`dtr+xonxoff` (the default), `dtr`, `xonxoff` or `none`.

Papyrium reads far faster than any serial line delivers, so it is rarely
busy. The pacing matters when something holds the reader up, and it is
what keeps a sender's bytes from being lost then.

| Option | `serial` | `rfc2217` | Default |
|---|---|---|---|
| `device` | the port or URL | | (required) |
| `host`, `port` | | where it listens | `localhost`, 2217 |
| `baudrate` | baud | | 9600 |
| `bytesize` | 7 or 8 | | 8 |
| `parity` | `none`, `odd` or `even` | | `none` |
| `stopbits` | 1 or 2 | | 1 |
| `busy` | as above | as above | `dtr+xonxoff` |
| `high-water`, `low-water` | bytes waiting | bytes waiting | 2048, 512 |
| `reopen-interval` | seconds between attempts to open a missing device | | 1 |

`papyrium describe-transport serial` and `describe-transport rfc2217`
describe each transport and its options.

Neither can be announced on the network with `--advertise`. A serial
line has no network address. No DNS-SD service type is agreed for RFC
2217, so nothing would look for one. `serve` refuses `--advertise` with
either and says why.

## Finding the serial port

**Linux.** A USB adapter appears as `/dev/ttyUSB0` (FTDI, Prolific,
CH340, CP210x chips) or `/dev/ttyACM0` (a device that is itself USB,
see below). Plug it in and look:

```sh
ls -l /dev/serial/by-id/
```

```
usb-FTDI_FT232R_USB_UART_A10K1234-if00-port0 -> ../../ttyUSB0
```

Prefer the `/dev/serial/by-id/` name: it names the adapter, so it stays
the same when the adapter is plugged into another socket or plugged in
again, where `ttyUSB0` may become `ttyUSB1`. To open the port, your user
must be in the `dialout` group (`uucp` on Arch Linux):

```sh
sudo usermod -aG dialout "$USER"     # then log out and in again
```

**macOS.** Each port appears twice, as `/dev/tty.…` and `/dev/cu.…`. Use
the `cu.` one: opening a `tty.` device waits for a carrier signal that a
printer cable never gives.

```sh
ls /dev/cu.*
```

```
/dev/cu.Bluetooth-Incoming-Port   /dev/cu.usbserial-A10K1234
```

**Windows.** Ports are `COM1`, `COM2`, and so on. Device Manager lists
them under *Ports (COM & LPT)*, or in PowerShell:

```powershell
[System.IO.Ports.SerialPort]::GetPortNames()
```

Windows lets only one program open a port at once. Close any terminal
program using it first.

## A real BBC Micro through a USB serial adapter

You need a USB adapter with an RS-232 connector, a 9-pin D, and a cable
from it to the BBC's RS423 socket. An adapter with bare 3.3 or 5 volt
pins (a "TTL" adapter) is the wrong kind: RS-232 and the BBC's RS423 use
higher, opposite-polarity voltages. The BBC's RS423 levels and an RS-232
adapter's work together over an ordinary length of cable.

The cable joins the printer's end, the adapter, to the BBC like this:

| Adapter (9-pin D) | | BBC RS423 |
|---|---|---|
| pin 2, RXD (received data) | ← | Data out |
| pin 4, DTR | → | CTS |
| pin 5, ground | — | 0 V |
| pin 3, TXD (transmitted data) | → | Data in (optional: carries XON and XOFF, which the BBC ignores) |

DTR to CTS is what lets the printer stop the BBC when it is busy. Without
it, as on a cable with only data and ground, the BBC sends without
pausing. Nothing is lost while Papyrium keeps up, which it nearly always
does.

Start the printer, here an Epson FX-80:

```sh
papyrium serve -t serial -T device=/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A10K1234-if00-port0 --model epson-fx80
```

```
papyrium: reading /dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A10K1234-if00-port0 at 9600 baud, 8N1
```

On the BBC, send printing to the serial port instead of the parallel
port, and print, as in [the guides' introduction](README.md#on-the-bbc):

```
*FX5,2
*FX8,7
*FX6,0
VDU 2
PRINT "HELLO"
VDU 1,12
VDU 3
```

`*FX5,2` chooses the serial printer. `*FX8,7` sets the BBC's sending
speed to 9600 baud, which is already its default. `*FX6,0` adds a line
feed after each carriage return. Other speeds are `*FX8,1` to `*FX8,8`
for 75, 150, 300, 1200, 2400, 4800, 9600 and 19200 baud. Give Papyrium
the same with `-T baudrate=`:

```sh
papyrium serve -t serial -T device=/dev/ttyUSB0 -T baudrate=19200     # with *FX8,8
```

The job appears in `papyrium-jobs/job-0001/` five seconds after the last
byte. Unplugging the adapter does not end the job. Papyrium says it lost
the device, opens it again when it returns, and carries on:

```
papyrium: lost /dev/ttyUSB0: ...; opening it again when it returns
papyrium: reading /dev/ttyUSB0 at 9600 baud, 8N1
```

On macOS and Windows only the device differs:

```sh
papyrium serve -t serial -T device=/dev/cu.usbserial-A10K1234 --model epson-fx80
papyrium serve -t serial -T device=COM3 --model epson-fx80
```

## Settings to match another sender

Any sender's settings can be matched. Here the printer is a Brother
M-1109 set as it left the factory for serial use, 1200 baud, with 7 data
bits, even parity and 2 stop bits:

```sh
papyrium serve -t serial -T device=/dev/ttyUSB0 \
    -T baudrate=1200 -T bytesize=7 -T parity=even -T stopbits=2 \
    --model brother-m1109
```

With 7 data bits, the top bit of every byte is lost, as on a real
printer, so graphics and characters above 127 do not survive.

A sender that is paced by XON and XOFF alone, over a three-wire cable
(data each way and ground), needs only those:

```sh
papyrium serve -t serial -T device=/dev/ttyUSB0 -T busy=xonxoff
```

A sender paced by DTR alone does not need the XON and XOFF bytes sent to
it:

```sh
papyrium serve -t serial -T device=/dev/ttyUSB0 -T busy=dtr
```

## A USB serial device

A device that is itself USB, such as a microcontroller bridging an old
computer's printer port, appears as a serial port without an adapter:
`/dev/ttyACM0` on Linux, `/dev/cu.usbmodem…` on macOS, a `COM` port on
Windows. Its baud rate makes no difference.

```sh
papyrium serve -t serial -T device=/dev/ttyACM0 --model epson-lx800
```

Both ways of showing busy reach such a device: the host passes changes
of DTR to it, and XON and XOFF arrive as data. Much USB serial firmware
takes DTR to mean "the host has the port open" (TinyUSB's
`tud_cdc_connected()` reports DTR), but Papyrium drops DTR to mean busy.
Firmware for a device that prints to Papyrium should take DTR low as
"wait", not as "the host went away".

## An emulator on a virtual cable

An emulator with a serial port that opens a host serial device reaches
Papyrium through a virtual null-modem cable: a pair of devices joined to
each other, the emulator opening one and Papyrium the other.

On Linux and macOS, socat makes the pair (`apt install socat`, `brew
install socat`):

```sh
socat -d -d pty,raw,echo=0,link=/tmp/printer pty,raw,echo=0,link=/tmp/computer
```

Leave it running, and in another terminal:

```sh
papyrium serve -t serial -T device=/tmp/printer --model epson-fx80
```

Point the emulator's serial port at `/tmp/computer`. A virtual pair of
this kind has no modem lines, so only XON and XOFF can show busy, and
Papyrium says so once:

```
papyrium: the serial line has no modem lines, so busy is not shown on DTR; XON/XOFF still shows it
```

To check the cable before involving an emulator, send a line from
Python. Wait for it to go with `flush()` before closing: bytes still on
their way when a pseudo-terminal closes can be lost.

```sh
uvx --from pyserial python -c "
import serial
port = serial.Serial('/tmp/computer')
port.write(b'HELLO\r\n\x0c')
port.flush()
port.close()"
```

On Windows, [com0com](https://com0com.sourceforge.net/) makes the pair,
such as `COM10` and `COM11`, and passes DTR and RTS across as DSR, DCD and
CTS, so both ways of showing busy work:

```powershell
papyrium serve -t serial -T device=COM10 --model epson-fx80
```

Point the emulator at `COM11`.

An emulator that sends its serial port over TCP rather than to a device
needs no cable. If it speaks RFC 2217, use [the `rfc2217`
transport](#rfc-2217). If it sends plain bytes, as MAME's null modem does
to a socket, use `raw-tcp` ([mame.md](mame.md)).

## A serial server on the network

A serial server, such as ser2net on a Raspberry Pi or a networked serial
device server, puts a real serial port on the network. With a real
computer's printer cable on that port, Papyrium connects out to it rather
than listening. Give its address as the device:

```sh
papyrium serve -t serial -T device=rfc2217://serialbox.local:4001 --model epson-fx80
papyrium serve -t serial -T device=socket://serialbox.local:4001 --model epson-fx80
```

Use `rfc2217://` if the server speaks RFC 2217, as ser2net can. Papyrium
then sets the port's baud rate and framing from its options, and its DTR
reaches the real cable. Use `socket://` if the server passes plain bytes;
its port's settings are then made on the server. Opening an `rfc2217://`
device needs pyserial-asyncio 1.0 or later, and Papyrium says so if an
older one is installed.

## RFC 2217

RFC 2217 carries a serial line over a TCP connection: the bytes, the
line's settings, and the modem lines. With the `rfc2217` transport,
Papyrium is the RFC 2217 server, the serial port at the end of the line,
and the sender is the client. Beebium's RS423 port reaches Papyrium this
way ([beebium.md](beebium.md#over-the-bbcs-serial-port)).

```sh
papyrium serve -t rfc2217 --model epson-lx800
```

```
papyrium: listening for RFC 2217 on localhost:2217
```

It listens on port 2217 of this machine. For senders on other machines,
listen on every interface with `-T host=`, and choose another port with
`-T port=`:

```sh
papyrium serve -t rfc2217 -T host= -T port=4001 --model epson-lx800
```

The client chooses the baud rate and framing, and Papyrium logs them
when they change. They make no other difference, because bytes rather
than bits cross the connection:

```
papyrium: connection from ('192.168.1.20', 50412)
papyrium: ('192.168.1.20', 50412) asks for 19200 baud, 8N1, flow control none
```

When busy, the printer sends XOFF and tells the client that CTS, DSR and
DCD have dropped, which is how a serial printer dropping DTR and RTS is
seen through a null modem. When ready again, it sends XON and raises
them. A client that passes CTS to its computer, as Beebium's does, paces
it exactly as a real printer would.

One sender is read at a time; another that connects meanwhile waits its
turn. A disconnect does not end the job. A client that speaks no Telnet
is read as it is, except for byte 255, which Telnet reserves; use
`raw-tcp` for such a sender.

To try it without an emulator, print from Python with pyserial's own RFC
2217 client:

```sh
uvx --from pyserial python -c "
import serial
port = serial.serial_for_url('rfc2217://localhost:2217', baudrate=9600)
port.write(b'HELLO OVER RFC 2217\r\n\x0c')
port.flush()
port.close()"
```

## Running as a service

A serial printer runs as a service as any other does
([running-as-a-service.md](running-as-a-service.md)). On Linux, give the
service the `dialout` group, and the device its `/dev/serial/by-id/`
name:

```ini
[Service]
User=USER
SupplementaryGroups=dialout
ExecStart=/home/USER/.local/bin/papyrium serve -t serial -T device=/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_A10K1234-if00-port0 --model epson-lx800 --name lx800-serial --output-dir /home/USER/papyrium-jobs
Restart=on-failure
```

The service may start before the adapter is plugged in: Papyrium waits
for the device and says so once.

## When it does not print

| What happens | Why, and what to do |
|---|---|
| `cannot open /dev/ttyUSB0: … Permission denied` | Your user is not in `dialout` (Linux); add it, and log in again. |
| `cannot open COM3: … Access is denied` (Windows) | Another program has the port open; close it. |
| `cannot open …: No such file or directory`, again and again | Wrong device name, or the adapter is not plugged in. Papyrium keeps trying, once a second. |
| Nothing happens on macOS | A `tty.` device is waiting for a carrier; use the `cu.` one. |
| Nothing arrives | Data out from the sender must reach the adapter's pin 2, RXD. A cable straight from a computer to a computer needs the data lines crossed (a null-modem cable). |
| Garbled characters | The baud rate, data bits, parity or stop bits differ from the sender's. On a BBC, check `*FX8`. |
| Every byte has its top bit cleared | 7 data bits on one end; match them. |
| Lines print over each other | The BBC sends CR alone; `*FX6,0`, or `-M auto-line-feed=yes`. |
| `--advertise` is refused | Neither transport can be announced; leave it out. |
| `the serial line has no modem lines` | A virtual pair or a pseudo-terminal: busy is shown by XON and XOFF only. |
