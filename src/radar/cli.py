"""Command line interface: `python -m radar <command>`."""

import logging

import psycopg
import typer

from radar.db.migrate import MigrationError, migrate, migration_status
from radar.settings import get_settings

app = typer.Typer(
    help="Praktikums-Radar: collect, enrich and match tech internship postings.",
    no_args_is_help=True,
)


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v", help="Debug logging.")) -> None:
    level = "DEBUG" if verbose else get_settings().log_level
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")


@app.command("migrate")
def migrate_cmd(
    status: bool = typer.Option(False, "--status", help="Only show which migrations are applied."),
) -> None:
    """Apply pending SQL migrations from sql/migrations/."""
    settings = get_settings()
    try:
        if status:
            for migration, applied in migration_status(
                settings.database_url, settings.migrations_dir
            ):
                mark = "applied" if applied else "pending"
                typer.echo(f"{mark:8} {migration.filename}")
            return
        done = migrate(settings.database_url, settings.migrations_dir)
    except MigrationError as exc:
        typer.secho(f"Migration error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    except psycopg.OperationalError as exc:
        typer.secho(
            "Cannot connect to PostgreSQL. Is the database running (docker compose up -d) "
            f"and DATABASE_URL correct?\n{exc}",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2) from exc
    if done:
        typer.echo(f"Applied {len(done)} migration(s): " + ", ".join(m.filename for m in done))
    else:
        typer.echo("Database schema is up to date.")
