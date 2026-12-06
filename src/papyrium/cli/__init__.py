"""The ``papyrium`` command: run a virtual vintage printer and inspect its jobs."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.metadata
import logging
import signal
import socket
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

import click
from asyoulikeit import ByAudience, Report, Reports, TableContent
from asyoulikeit.cli import (
    describe_formatter_command,
    describe_report_command,
    list_formatters_command,
    list_reports_command,
    report_output,
)
from exit_codes import ExitCode

from papyrium.cli.help import use_plain_help
from papyrium.cli.plugins import (
    ADVERTISERS,
    AXES,
    MODELS,
    TRANSPORTS,
    Axis,
    create_outputs,
    parse_options,
    parse_output_options,
)
from papyrium.core.advertising import Advertising
from papyrium.core.instance import PrinterInstance, default_printer_name
from papyrium.core.jobs import (
    CAPTURE_FILENAME,
    JOB_RECORD_FILENAME,
    JobEndReason,
    JobRecord,
    JobStore,
)
from papyrium.core.model import PrinterModel
from papyrium.core.rendering import JobRenderer, JobRendering
from papyrium.core.spooler import Spooler
from papyrium.exception import ConfigurationError, DataError, handled_errors
from papyrium.extension import describe_extension

__all__ = ["cli"]

_DEFAULT_TRANSPORT_NAME = "raw-tcp"
_DEFAULT_ADVERTISER_NAME = "mdns"
_DEFAULT_MODEL_NAME = "epson-fx80"
_DEFAULT_OUTPUT_NAMES = ("png", "pdf")
_DEFAULT_OUTPUT_DIRNAME = "papyrium-jobs"
_DEFAULT_IDLE_TIMEOUT_SECONDS = 5.0
_READ_SIZE = 65536
_DEFAULT_SEND_PORT = 9100
_CONNECT_TIMEOUT_SECONDS = 10.0


def _print_error(line: str, is_continuation: bool = False) -> None:
    click.secho(line, err=True, fg="yellow" if is_continuation else "red")


class _BoundaryGroup(click.Group):
    """Runs every command inside the handled_errors boundary, honouring --debug."""

    def invoke(self, ctx: click.Context):
        debug = bool(ctx.params.get("debug", False))
        with handled_errors(_print_error, debug=debug):
            return super().invoke(ctx)


@click.group(cls=_BoundaryGroup)
@click.option("--debug", is_flag=True, help="Show full tracebacks for errors.")
@click.version_option(importlib.metadata.version("papyrium"), prog_name="papyrium")
def cli(debug: bool) -> None:
    """Papyrium, a virtual vintage printer."""


_OUTPUT_DIR = click.option(
    "--output-dir",
    "output_dirpath",
    default=_DEFAULT_OUTPUT_DIRNAME,
    show_default=True,
    type=click.Path(file_okay=False, path_type=Path),
    help="Directory holding one numbered subdirectory per job.",
)

_MODEL_OPTION = click.option(
    "--model-option",
    "-M",
    "model_options",
    multiple=True,
    metavar="KEY=VALUE",
    callback=parse_options,
    help="An option for the printer model, such as auto-line-feed=yes (repeatable).",
)

_OUTPUT = click.option(
    "--output",
    "-o",
    "output_names",
    multiple=True,
    help="An output to write pages with (repeatable; default: png and pdf).",
)

_OUTPUT_OPTION = click.option(
    "--output-option",
    "-O",
    "output_options",
    multiple=True,
    metavar="OUTPUT.KEY=VALUE",
    callback=parse_output_options,
    help="An option for an output, such as png.dpi=300 (repeatable).",
)


@cli.command()
@click.option(
    "--transport",
    "-t",
    "transport_name",
    default=_DEFAULT_TRANSPORT_NAME,
    show_default=True,
    help="Transport plug-in to receive bytes on.",
)
@click.option(
    "--transport-option",
    "-T",
    "transport_options",
    multiple=True,
    metavar="KEY=VALUE",
    callback=parse_options,
    help="An option for the transport, such as port=9100 (repeatable).",
)
@click.option(
    "--model",
    "-m",
    "model_name",
    default=_DEFAULT_MODEL_NAME,
    show_default=True,
    help="The printer model to emulate.",
)
@_MODEL_OPTION
@_OUTPUT
@_OUTPUT_OPTION
@click.option(
    "--capture-only", is_flag=True, help="Capture jobs without interpreting them into pages."
)
@_OUTPUT_DIR
@click.option(
    "--idle-timeout",
    "idle_timeout_seconds",
    type=click.FloatRange(min=0),
    default=_DEFAULT_IDLE_TIMEOUT_SECONDS,
    show_default=True,
    help="Seconds without bytes after which a job ends; 0 never ends one.",
)
@click.option(
    "--name",
    "printer_name",
    default=None,
    help="The printer's name; default: its model's, such as 'Epson FX-80 (Papyrium)'.",
)
@click.option(
    "--advertise",
    is_flag=True,
    help="Announce the printer on the local network (multicast DNS, as Bonjour and "
    "Avahi do); unless -T host= is given, it then listens on every interface.",
)
def serve(
    transport_name: str,
    transport_options: dict[str, str],
    model_name: str,
    model_options: dict[str, str],
    output_names: tuple[str, ...],
    output_options: dict[str, dict[str, str]],
    capture_only: bool,
    output_dirpath: Path,
    idle_timeout_seconds: float,
    printer_name: str | None,
    advertise: bool,
) -> None:
    """Run a printer until interrupted, printing every job it receives.

    Each job gets a numbered directory under ``--output-dir`` holding its
    raw bytes (``capture.prn``), a record (``job.json``) and its pages, as
    written by each ``--output``, which appear as the paper is ejected. A
    job ends after ``--idle-timeout`` seconds without bytes, or at
    shutdown; a disconnect never ends one. The printer keeps a UUID in
    ``--output-dir``, and each job records it with the printer's name.

    With ``--advertise`` the printer is announced on the local network
    while it runs, under its name, so that senders can find it.

    With ``--capture-only`` the model need not be installed: each job
    records the model and options asked for, so that ``render`` can print
    it wherever that model is installed.
    """
    if advertise:
        _require_advertisable(transport_name)
    transport = TRANSPORTS.create(
        transport_name,
        transport_options_for(transport_name, transport_options, advertise=advertise),
    )
    logging.basicConfig(level=logging.INFO, format="papyrium: %(message)s")
    model = _serving_model(model_name, model_options, capture_only=capture_only)
    renderer = None
    if not capture_only:
        outputs = create_outputs(output_names or _DEFAULT_OUTPUT_NAMES, output_options)
        renderer = JobRenderer(model, outputs)
    store = JobStore(output_dirpath)
    printer_setup = _printer_setup(store, model_name, model_options, model, printer_name)
    spooler = Spooler(
        transport,
        store,
        idle_timeout_seconds=idle_timeout_seconds,
        printer_setup=printer_setup,
        listener=renderer,
    )
    advertising = None
    if advertise:
        advertising = Advertising(
            ADVERTISERS.create(_DEFAULT_ADVERTISER_NAME, {}),
            name=printer_setup["name"],
            printer_uuid=uuid.UUID(printer_setup["uuid"]),
            model=model,
        )
    instance = PrinterInstance(transport, spooler, renderer, advertising=advertising)
    asyncio.run(_serve_until_signalled(instance))


def _printer_setup(
    store: JobStore,
    model_name: str,
    model_options: dict[str, str],
    model: PrinterModel | None,
    printer_name: str | None,
) -> dict[str, Any]:
    """How the printer whose jobs *store* holds is set up, as each job records it.

    The model and its options let the capture be printed again; the name
    and the store's UUID say which printer took the job.
    """
    return {
        "model": model_name,
        "options": dict(model_options) if model is None else model.config,
        "name": printer_name or default_printer_name(None if model is None else model.identity()),
        "uuid": str(store.printer_uuid()),
    }


def _serving_model(
    model_name: str, model_options: dict[str, str], *, capture_only: bool
) -> PrinterModel | None:
    """The printer model to serve as, or None when capturing for a model not installed here.

    Capturing needs no printer model: a job records the model and options
    asked for, so it can be printed where that model is installed.
    """
    if model_name in MODELS.names():
        return MODELS.create(model_name, model_options)
    installed = ", ".join(MODELS.names()) or "none"
    if not capture_only:
        raise ConfigurationError(
            f"no model named {model_name!r}; installed models: {installed}; "
            "to capture jobs without printing them, add --capture-only"
        )
    logging.getLogger(__name__).warning(
        "capturing only: model %r is not installed here (installed: %s); "
        "each job records it so it can be printed where it is",
        model_name,
        installed,
    )
    return None


def advertisable_protocols(transport_name: str) -> tuple[str, ...]:
    """The protocols of *transport_name*'s endpoints that the advertiser can announce."""
    advertiser_class = ADVERTISERS.plugin_class(_DEFAULT_ADVERTISER_NAME)
    return tuple(
        protocol
        for protocol in TRANSPORTS.plugin_class(transport_name).endpoint_protocols()
        if advertiser_class.announces(protocol)
    )


def _require_advertisable(transport_name: str) -> None:
    """Refuse ``--advertise`` for a transport with no endpoint the advertiser can announce."""
    if advertisable_protocols(transport_name):
        return
    protocols = TRANSPORTS.plugin_class(transport_name).endpoint_protocols()
    why = (
        f"the {_DEFAULT_ADVERTISER_NAME} advertiser cannot announce {', '.join(protocols)}"
        if protocols
        else "it does not listen on the network"
    )
    raise ConfigurationError(
        f"the {transport_name} transport has nothing to advertise: {why}; leave out --advertise"
    )


def transport_options_for(
    transport_name: str, options: dict[str, str], *, advertise: bool
) -> dict[str, str]:
    """The options to build the transport with: when advertising, those that make it
    listen on every interface, under any the user gave."""
    if not advertise:
        return dict(options)
    return {**TRANSPORTS.plugin_class(transport_name).all_interfaces_options(), **options}


async def _serve_until_signalled(instance: PrinterInstance) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(signal_number, stop.set)
    await instance.run(stop)


@cli.command()
@click.argument("capture_path", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--model",
    "-m",
    "model_name",
    default=None,
    help="The printer model; default: the one recorded with the job, else epson-fx80.",
)
@_MODEL_OPTION
@_OUTPUT
@_OUTPUT_OPTION
@click.option(
    "--output-dir",
    "output_dirpath",
    default=None,
    type=click.Path(file_okay=False, path_type=Path),
    help="Where to write pages; default: the job directory, or beside the capture file.",
)
@report_output(reports={"files": "Files written."})
def render(
    capture_path: Path,
    model_name: str | None,
    model_options: dict[str, str],
    output_names: tuple[str, ...],
    output_options: dict[str, dict[str, str]],
    output_dirpath: Path | None,
):
    """Print a captured job again, from a job directory or a raw capture file.

    Given a job directory, the printer model and options recorded with the
    job are used unless ``--model`` is given; ``-M`` options are applied on
    top. The same capture and setup always give identical pages.
    """
    if capture_path.is_dir():
        capture_filepath = capture_path / CAPTURE_FILENAME
        if not capture_filepath.is_file():
            raise DataError(f"{capture_path} holds no {CAPTURE_FILENAME}")
        setup = None
        if (capture_path / JOB_RECORD_FILENAME).is_file():
            setup = JobRecord.read(capture_path).printer_setup
        default_dirpath = capture_path
    else:
        capture_filepath, setup, default_dirpath = capture_path, None, capture_path.parent
    if model_name is None and setup is not None:
        model_name = setup["model"]
        model_options = {**setup.get("options", {}), **model_options}
    model = MODELS.create(model_name or _DEFAULT_MODEL_NAME, model_options)
    outputs = create_outputs(output_names or _DEFAULT_OUTPUT_NAMES, output_options)

    def chunks():
        with open(capture_filepath, "rb") as capture:
            while chunk := capture.read(_READ_SIZE):
                yield chunk

    return _print_job(
        chunks(), model, outputs, output_dirpath or default_dirpath, source=str(capture_filepath)
    )


def _print_job(chunks, model, outputs, dirpath: Path, *, source: str) -> Reports:
    """Print a job's bytes with *model* into *outputs*, reporting the files written."""
    dirpath.mkdir(parents=True, exist_ok=True)
    rendering = JobRendering(model, outputs, dirpath)
    for chunk in chunks:
        rendering.feed(chunk)
    filepaths = rendering.finish()
    table = TableContent(title=f"{rendering.page_count} pages from {source}")
    table.add_column("path", "File", header=True)
    for filepath in filepaths:
        table.add_row(path=str(filepath))
    return Reports(files=Report(data=table))


@cli.command("print")
@click.argument("input_file", metavar="FILE", type=click.File("rb"))
@click.option(
    "--model",
    "-m",
    "model_name",
    default=_DEFAULT_MODEL_NAME,
    show_default=True,
    help="The printer model to print with.",
)
@_MODEL_OPTION
@_OUTPUT
@_OUTPUT_OPTION
@_OUTPUT_DIR
@click.option(
    "--name",
    "printer_name",
    default=None,
    help="The printer's name; default: its model's, such as 'Epson FX-80 (Papyrium)'.",
)
@report_output(reports={"files": "Files written."})
def print_job(
    input_file: BinaryIO,
    model_name: str,
    model_options: dict[str, str],
    output_names: tuple[str, ...],
    output_options: dict[str, dict[str, str]],
    output_dirpath: Path,
    printer_name: str | None,
):
    """Print a file, or standard input given ``-``, as one job.

    For printer output an emulator saves all at once, such as b2's Save
    printer buffer. The job is made as ``serve`` makes one: a numbered
    directory under ``--output-dir`` holding the bytes (``capture.prn``),
    a record (``job.json``) and the pages, numbered after the jobs already
    there. The job ends where the input ends.
    """
    source = _input_name(input_file)
    model = MODELS.create(model_name, model_options)
    outputs = create_outputs(output_names or _DEFAULT_OUTPUT_NAMES, output_options)
    chunk = input_file.read(_READ_SIZE)
    if not chunk:
        raise DataError(f"{source} holds no bytes; nothing printed")
    store = JobStore(output_dirpath)
    job = store.create_job(
        transport_name="print",
        printer_setup=_printer_setup(store, model_name, model_options, model, printer_name),
    )
    rendering = JobRendering(model, outputs, job.dirpath)
    try:
        while chunk:
            job.append(chunk)
            rendering.feed(chunk)
            chunk = input_file.read(_READ_SIZE)
    finally:
        job.close(JobEndReason.END_OF_INPUT)
    filepaths = rendering.finish()
    table = TableContent(
        title=f"job {job.number}: {rendering.page_count} pages from {source}, in {job.dirpath}"
    )
    table.add_column("path", "File", header=True)
    for filepath in filepaths:
        table.add_row(path=str(filepath))
    return Reports(files=Report(data=table))


@cli.command()
@click.argument("input_file", metavar="FILE", type=click.File("rb"))
@click.option(
    "--host", default="localhost", show_default=True, help="Where the printer is listening."
)
@click.option(
    "--port",
    default=_DEFAULT_SEND_PORT,
    show_default=True,
    type=click.IntRange(1, 65535),
    help="The printer's raw TCP port.",
)
@report_output(reports={"sent": "What was sent, and where."})
def send(input_file: BinaryIO, host: str, port: int):
    """Send a file, or standard input given ``-``, to a running printer.

    The bytes go to the printer's raw TCP port, as ``serve`` listens on by
    default, so the job is that printer's own: it is captured, printed and
    listed with its other jobs. As for any connection, the printer ends
    the job by its own rules, usually its idle timeout, not when the
    connection closes.
    """
    source = _input_name(input_file)
    place = f"{host}:{port}"
    try:
        connection = socket.create_connection((host, port), timeout=_CONNECT_TIMEOUT_SECONDS)
    except OSError as error:
        raise ConfigurationError(
            f"cannot reach a printer at {place}: {error}", exit_code=ExitCode.UNAVAILABLE
        ) from error
    byte_count = 0
    with connection:
        # A printer that stops reading holds the sender, for as long as it likes.
        connection.settimeout(None)
        try:
            while chunk := input_file.read(_READ_SIZE):
                connection.sendall(chunk)
                byte_count += len(chunk)
        except OSError as error:
            raise ConfigurationError(
                f"the connection to {place} failed after {byte_count} bytes: {error}",
                exit_code=ExitCode.UNAVAILABLE,
            ) from error
    table = TableContent(title=f"sent {source} to {place}")
    table.add_column("destination", "Printer", header=True)
    table.add_column("byte_count", "Bytes")
    table.add_row(destination=place, byte_count=byte_count)
    return Reports(sent=Report(data=table))


def _input_name(input_file: BinaryIO) -> str:
    """How to name a FILE argument in messages: its path, or standard input."""
    name = getattr(input_file, "name", None)
    if not isinstance(name, str) or name in ("-", "<stdin>"):
        return "standard input"
    return name


@cli.command()
@click.argument("model_name", metavar="MODEL")
@_MODEL_OPTION
@_OUTPUT
@_OUTPUT_OPTION
@click.option(
    "--output-dir",
    "output_dirpath",
    default=None,
    type=click.Path(file_okay=False, path_type=Path),
    help="Where to write pages; default: papyrium-demo-MODEL.",
)
@report_output(reports={"files": "Files written."})
def demo(
    model_name: str,
    model_options: dict[str, str],
    output_names: tuple[str, ...],
    output_options: dict[str, dict[str, str]],
    output_dirpath: Path | None,
):
    """Print a printer model's demonstration page, showing what it can do.

    The page is a job Papyrium writes itself for the model; ``-M`` options
    set the printer up, for example its paper, as for ``serve``.
    """
    model = MODELS.create(model_name, model_options)
    outputs = create_outputs(output_names or _DEFAULT_OUTPUT_NAMES, output_options)
    target_dirpath = output_dirpath or Path(f"papyrium-demo-{model_name}")
    return _print_job([model.demo()], model, outputs, target_dirpath, source=f"{model_name}'s demo")


@cli.command("list-jobs")
@_OUTPUT_DIR
@report_output(reports={"jobs": "Jobs captured in the output directory."})
def list_jobs(output_dirpath: Path):
    """List the jobs captured in an output directory."""
    table = TableContent(title=str(output_dirpath))
    table.add_column("number", "Job", header=True)
    table.add_column("transport", "Transport")
    table.add_column("model", "Model")
    table.add_column("started_at", "Started")
    table.add_column("ended_at", "Ended")
    table.add_column("end_reason", "Ended by")
    table.add_column("byte_count", "Bytes")
    for record in JobStore(output_dirpath).records():
        setup = record.printer_setup or {}
        table.add_row(
            number=record.number,
            transport=record.transport_name,
            model=setup.get("model", ""),
            started_at=_timestamp_cell(record.started_at),
            ended_at=_timestamp_cell(record.ended_at),
            end_reason=ByAudience(
                machine=None if record.end_reason is None else record.end_reason.value,
                human="" if record.end_reason is None else record.end_reason.value,
            ),
            byte_count=record.byte_count,
        )
    return Reports(jobs=Report(data=table))


def _timestamp_cell(when: datetime | None) -> ByAudience:
    """Full ISO 8601 for machines; local time to the second for humans."""
    if when is None:
        return ByAudience(machine=None, human="")
    return ByAudience(
        machine=when.isoformat(),
        human=when.astimezone().isoformat(sep=" ", timespec="seconds"),
    )


def _list_command(axis: Axis) -> click.Command:
    @click.command(f"list-{axis.plural}", help=f"List the installed {axis.plural}.")
    @report_output(reports={axis.plural: axis.summary})
    def list_plugins():
        table = TableContent(title=axis.plural.capitalize())
        table.add_column("name", "Name", header=True)
        table.add_column("description", "Description")
        for name in axis.names():
            table.add_row(
                name=name,
                description=describe_extension(axis.kind, axis.namespace, name, summary=True),
            )
        return Reports(**{axis.plural: Report(data=table)})

    return list_plugins


def _describe_command(axis: Axis) -> click.Command:
    @click.command(
        f"describe-{axis.singular}", help=f"Describe one of the installed {axis.plural}."
    )
    @click.argument("name")
    def describe_plugin(name: str) -> None:
        if name not in axis.names():
            raise ConfigurationError(
                f"no {axis.singular} named {name!r}; installed {axis.plural}: "
                f"{', '.join(axis.names()) or 'none'}"
            )
        click.echo(describe_extension(axis.kind, axis.namespace, name))

    return describe_plugin


for _axis in AXES:
    cli.add_command(_list_command(_axis))
    cli.add_command(_describe_command(_axis))

cli.add_command(list_formatters_command(), name="list-report-formats")
cli.add_command(describe_formatter_command(), name="describe-report-format")
cli.add_command(list_reports_command(), name="list-reports")
cli.add_command(describe_report_command(), name="describe-report")

use_plain_help(cli)
