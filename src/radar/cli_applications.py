"""CLI for the application tracker: `radar applications ...` and `radar mail ...`."""

from pathlib import Path

import psycopg
import typer

from radar.db import applications as app_db
from radar.settings import PROJECT_ROOT, get_settings

applications_app = typer.Typer(help="Your own applications and their status.", no_args_is_help=True)

DEFAULT_ARTIFACT_EXPORT = PROJECT_ROOT / "referenz" / "artifact" / "bewerbungen.json"


def _connect() -> psycopg.Connection[tuple[object, ...]]:
    try:
        return psycopg.connect(get_settings().database_url, autocommit=True)
    except psycopg.OperationalError as exc:
        typer.secho(
            f"Cannot connect to PostgreSQL (DATABASE_URL).\n{exc}", fg=typer.colors.RED, err=True
        )
        raise typer.Exit(code=2) from exc


@applications_app.command("import")
def import_cmd(
    path: str = typer.Argument(
        str(DEFAULT_ARTIFACT_EXPORT), help="bewerbungen.json exported from the earlier tracker."
    ),
) -> None:
    """Import applications from the old artifact. Safe to repeat: known entries are skipped."""
    with _connect() as conn, conn.transaction():
        summary = app_db.import_artifact(conn, Path(path))
    typer.echo(
        f"Imported {summary.created} applications ({summary.events} history entries), "
        f"{summary.unchanged} already known; {summary.mails_marked} mails marked as handled."
    )


@applications_app.command("list")
def list_cmd() -> None:
    """Current status of every application."""
    with _connect() as conn:
        rows = app_db.overview(conn)
    if not rows:
        typer.echo("No applications yet. Import them with `radar applications import`.")
        return
    for r in rows:
        changed = r.last_change.isoformat() if r.last_change else "          "
        title = f" - {r.title}" if r.title else ""
        typer.echo(f"{r.status:21} {changed}  {r.company_name}{title}")
        if r.appointment:
            typer.echo(f"{'':33}Termin: {r.appointment}")
