from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from importlib.metadata import version
from typing import Annotated

import typer
from rich.console import Console

from orbee import render
from orbee.core.errors import OrbeeError
from orbee.settings import load_settings
from orbee.wiring import Services, gcp_services

app = typer.Typer(
    name="orbee",
    help="Understand your Google Cloud platform, across projects. Read-only.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)

_WINDOW = re.compile(r"^(\d+)([mhd])$")
_UNITS = {"m": "minutes", "h": "hours", "d": "days"}


class Output(StrEnum):
    TABLE = "table"
    JSON = "json"


def services() -> Services:  # monkeypatched in tests
    return gcp_services(load_settings())


def parse_window(value: str) -> timedelta:
    """`30m`, `24h`, `7d` → timedelta."""
    match = _WINDOW.match(value.strip())
    if match is None or int(match.group(1)) == 0:
        raise typer.BadParameter(f"{value!r}: expected a positive duration such as 30m, 24h or 7d")
    amount, unit = match.groups()
    return timedelta(**{_UNITS[unit]: int(amount)})


def _version_callback(show: bool) -> None:
    if show:
        typer.echo(f"orbee {version('orbee')}")
        raise typer.Exit


@app.callback()
def main(
    _version: Annotated[
        bool, typer.Option("--version", callback=_version_callback, is_eager=True, help="Show the version and exit.")
    ] = False,
) -> None:
    pass


@app.command()
def changes(
    since: Annotated[str, typer.Option(help="Look-back window: 30m, 24h, 7d.")] = "24h",
    project: Annotated[
        list[str] | None, typer.Option("--project", "-p", help="Only this project ID (repeatable).")
    ] = None,
    limit: Annotated[int, typer.Option(min=1, max=5000, help="Maximum number of changes shown.")] = 200,
    output: Annotated[Output, typer.Option("--output", "-o")] = Output.TABLE,
) -> None:
    """What changed on the platform: deployments, IAM, configuration (Admin Activity audit logs)."""
    window = parse_window(since)
    try:
        report = services().list_changes(datetime.now(UTC) - window, project or (), limit)
    except OrbeeError as exc:
        Console(stderr=True).print(f"[red]error:[/] {exc}")
        raise typer.Exit(code=1) from exc

    if output is Output.JSON:
        typer.echo(render.changes_json(report))
    else:
        render.changes_table(report, Console())
