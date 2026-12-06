# Running Papyrium as a service

`papyrium serve` runs in the foreground until it is stopped, and logs to
standard error, which is what a service manager expects of it. It finishes
the job in hand when stopped with SIGTERM.

## Linux, with systemd

Install Papyrium as the user it will run as, with
[uv](https://docs.astral.sh/uv/):

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
uv tool install papyrium
```

Papyrium needs Python 3.12 or later, and uv fetches one if the system's is
older, as on Debian 12 and Raspberry Pi OS based on it (Python 3.11), where
`pipx install papyrium` fails. Either way the command is in
`~/.local/bin`; `which papyrium` says where yours is.

Save this unit as `/etc/systemd/system/papyrium.service`, with your own
user name in place of `USER`:

```ini
[Unit]
Description=Papyrium virtual printer
Wants=network-online.target
After=network-online.target

[Service]
User=USER
ExecStart=/home/USER/.local/bin/papyrium serve --model epson-lx800 --advertise --name lx800 --output-dir /home/USER/papyrium-jobs
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Then start it, now and whenever the machine starts, and watch its log:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now papyrium
journalctl -u papyrium -f
```

It runs the printer as that user, writing jobs to their `papyrium-jobs`.
Stopping it (`systemctl stop`, or shutting down) sends SIGTERM, and the job
in hand is ended and printed before it exits; if it fails, systemd starts
it again. Upgrade with `uv tool upgrade papyrium` and
`sudo systemctl restart papyrium`.

Give `--output-dir` in full: the default, `papyrium-jobs`, is relative to
the directory the service starts in. To run a second printer, copy the unit
under another name, and give it its own `-T port=` and `--output-dir`.

A serial printer is served the same way, with `-T device=` and the
`dialout` group, as described in [serial.md](serial.md#running-as-a-service).

This was tried with Papyrium 0.4.1 on Debian 13 under systemd 257, in a
container: the service started at boot, printed a job, ended and printed
the job in hand when stopped, and was restarted when killed.
