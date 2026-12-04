# Running Papyrium as a service

`papyrium serve` runs in the foreground until it is stopped, and logs to
standard error, which is what a service manager expects of it. It finishes
the job in hand when stopped with SIGTERM.

## Linux, with systemd

This unit has not been tried on a Linux machine yet; please report anything
that needs changing.

Save it as `/etc/systemd/system/papyrium.service`, with your own user name
in place of `USER`. `pipx` and `uv tool` install `papyrium` in
`~/.local/bin`; `which papyrium` says where yours is.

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

Give `--output-dir` in full: the default, `papyrium-jobs`, is relative to
the directory the service starts in. To run a second printer, copy the unit
under another name, and give it its own `-T port=` and `--output-dir`.
