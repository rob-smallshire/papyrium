# Printing from Beebium

Beebium connects its BBC Micro's printer port to a printer over TCP, the
way a network printer is reached on port 9100. It can also carry the
BBC's RS423 serial port to a serial printer, [over RFC
2217](#over-the-bbcs-serial-port). Papyrium's `raw-tcp`
transport, the default for `papyrium serve`, is that printer. Bytes go
across as the BBC prints them.

## Start Papyrium

```sh
papyrium serve
```

It listens on port 9100 on this machine. Choose the printer with
`--model`, such as `papyrium serve --model star-lc10`, and set its
switches with `-M`.

## Give Beebium a printer

In Beebium's window, when making the machine:

1. **File > New...**, then **New Machine...**
2. Under **Peripherals**, beside **Printer Port**, click **+ Add**.
3. Choose **Network Printer** and click **Add**.
4. Set its host and port if Papyrium is anywhere other than
   `localhost:9100`, the default.

The Network Printer is Beebium's `tcp-printer` peripheral, on the BBC's
parallel port.

From the command line, the same is:

```sh
beebium-model-b --tcp-printer host=localhost:port=9100
```

Papyrium may run on another machine: serve with `-T host=` to listen on
every interface (or with `--advertise`, which also announces it on the
local network), and give that machine's name or address as the host.

## Print

On the BBC, as described in [the guides' introduction](README.md#on-the-bbc):

```
*FX6,0
*FX5,1
VDU 2
PRINT "HELLO"
VDU 1,12
VDU 3
```

The job appears in `papyrium-jobs/job-0001/` five seconds after the last
byte, as `page-0001.png` and `job.pdf`. Closing Beebium, or restarting
Papyrium, does not end a job early or lose its bytes: a job ends only when
the bytes stop.

`integration/beebium/` holds tests that drive a real Beebium BBC Micro to
print this way.

## Over the BBC's serial port

A BBC prints to a serial printer through its RS423 port. Beebium carries
that port over the network with RFC 2217, and Papyrium's `rfc2217`
transport is the printer at the other end
([serial.md](serial.md#rfc-2217)).

Start Papyrium listening for RFC 2217:

```sh
papyrium serve -t rfc2217 --model epson-fx80
```

It listens on port 2217 of this machine.

In Beebium's window, when making the machine:

1. **File > New...**, then **New Machine...**
2. Under **Peripherals**, beside **Serial Port**, click **+ Add**.
3. Choose **RFC 2217 Serial (client)** and click **Add**.
4. Set **Server URL** to `rfc2217://localhost:2217`. Leave the rest
   as they are, **Flow control** `none` among them.

From the command line, the same is:

```sh
beebium-model-b --rfc2217-client-serial url="rfc2217://localhost:2217"
```

or `host=localhost:port=2217`, the URL quoted because of its colons. It
also takes `:baud=`, `:framing=`, `:flow=` and `:dtr=`. Beebium sends
these settings to Papyrium, which logs them (19200 baud, 8N1 by default)
and otherwise ignores them. The speed bytes actually travel at is the
BBC's own, set with `*FX8`.

Then print on the BBC, choosing the serial printer:

```
*FX6,0
*FX5,2
VDU 2
PRINT "HELLO"
VDU 1,12
VDU 3
```

When Papyrium is busy it drops CTS. Beebium passes this on to the BBC,
which waits as it would for a real printer. Papyrium also sends XON and
XOFF, which arrive at the BBC as received bytes and do nothing; serve
with `-T busy=dtr` to leave them out.

Beebium connects by itself, trying again every half second, so Papyrium
may start before or after it, or restart. While Papyrium is away, the
BBC sees CTS dropped and waits. Bytes already on their way when the
connection drops are lost. The serial port's state, and any error, show
in the machine's Serial sidebar.

If the BBC does not wait for CTS, try `*FX2,2`, which enables RS423 for
input, before printing.
