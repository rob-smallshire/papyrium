# Printing from MAME

MAME emulates the BBC Micro (`bbcb`, `bbcm` and their relatives) with a
Centronics printer on its parallel port. The printer's output, the
"printout" medium `-prin`, can be a file or a TCP connection to Papyrium.
You need MAME's BBC ROMs in its rompath; `mame -verifyroms bbcb` checks
them.

## Live, over TCP

Start Papyrium first:

```sh
papyrium serve
```

then MAME, with the printout connected to Papyrium's port:

```sh
mame bbcb -prin socket.127.0.0.1:9100
```

Each byte goes to Papyrium as the BBC prints it. Use an IPv4 address such as `127.0.0.1`: MAME's sockets
are IPv4 only.

- **Start Papyrium first.** If nothing is listening, MAME listens on the
  port itself instead, holding it so that Papyrium cannot start there,
  and throws away everything printed.
- MAME does not reconnect: if Papyrium stops, mount the printout again
  from MAME's File Manager, or restart MAME.

## Through a file

```sh
mame bbcb -prin ~/bbc-printer.prn
papyrium serve -t file-follow -T filepath=~/bbc-printer.prn -T from-start=yes
```

MAME writes each byte as it prints. Name a file that does not exist yet:
MAME overwrites an existing file from its start without shortening it, so
an older, longer printout's end would be left behind it.

## From the serial port

A BBC printing to a serial printer (`*FX5,2`) sends to its RS423 port.
MAME puts a null modem in that slot and sends what crosses it to a
"bitbanger", which takes the same `socket.` addresses as the printout.
The bytes arrive plain, with no protocol around them, so Papyrium's
default `raw-tcp` transport takes them:

```sh
papyrium serve
mame bbcb -rs423 null_modem -bitb socket.127.0.0.1:9100
```

On the BBC, choose the serial printer and its speed before printing:

```
*FX5,2
*FX8,7
```

The null modem's own baud rate and framing must match the BBC's. Its
defaults, 9600 baud and 8N1, match `*FX8,7`, which is also the BBC's
default; change them in MAME's machine configuration if the BBC is set
otherwise. Over a plain socket Papyrium cannot show MAME's BBC that it
is busy, as a serial printer would; it reads far faster than a serial
line delivers, so it rarely needs to. More on
printing over a serial line is in [serial.md](serial.md).

## Print

On the BBC, as described in [the guides' introduction](README.md#on-the-bbc).

MAME types an `-autoboot_command` at the emulated keyboard's speed, so a
long command typed that way needs time to finish before printing starts.
