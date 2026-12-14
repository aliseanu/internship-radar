"""Command line interface: `python -m radar <command>`."""

import logging

import psycopg
import typer

from radar.config import EightfoldConfig, GreenhouseConfig, WorkdayConfig, load_companies
from radar.db.migrate import MigrationError, migrate, migration_status
from radar.http import PoliteClient, SourceError
from radar.llm import MissingApiKeyError, create_provider
from radar.pipeline.enrich import run_enrich
from radar.pipeline.fetch import TooSoonError, run_fetch
from radar.settings import Settings, get_settings
from radar.skills import load_taxonomy

app = typer.Typer(
    help="Praktikums-Radar: collect, enrich and match tech internship postings.",
    no_args_is_help=True,
)
sources_app = typer.Typer(help="Inspect the configured sources.", no_args_is_help=True)
app.add_typer(sources_app, name="sources")


def _client(settings: Settings) -> PoliteClient:
    return PoliteClient(
        settings.user_agent, settings.request_delay_seconds, settings.request_timeout_seconds
    )


def _db_unreachable(exc: Exception) -> typer.Exit:
    typer.secho(
        "Cannot connect to PostgreSQL. Is the database running (docker compose up -d) "
        f"and DATABASE_URL correct?\n{exc}",
        fg=typer.colors.RED,
        err=True,
    )
    return typer.Exit(code=2)


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v", help="Debug logging.")) -> None:
    level = "DEBUG" if verbose else get_settings().log_level
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    # httpx logs every request at INFO; our client already logs what matters.
    logging.getLogger("httpx").setLevel(logging.DEBUG if verbose else logging.WARNING)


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
        raise _db_unreachable(exc) from exc
    if done:
        typer.echo(f"Applied {len(done)} migration(s): " + ", ".join(m.filename for m in done))
    else:
        typer.echo("Database schema is up to date.")


@app.command("fetch")
def fetch_cmd(
    company: str | None = typer.Option(None, "--company", "-c", help="Only this company slug."),
    force: bool = typer.Option(
        False, "--force", help="Ignore the once-per-day limit (manual exception)."
    ),
) -> None:
    """Fetch current postings from all active companies and store them with history."""
    settings = get_settings()
    companies = load_companies(settings.config_dir / "companies.yaml")
    try:
        with _client(settings) as client:
            summary = run_fetch(settings.database_url, companies, client, only=company, force=force)
            requests = client.request_count
    except TooSoonError as exc:
        typer.secho(str(exc), fg=typer.colors.YELLOW, err=True)
        raise typer.Exit(code=3) from exc
    except psycopg.OperationalError as exc:
        raise _db_unreachable(exc) from exc

    typer.echo(f"{'company':12} {'status':17} {'found':>5} {'new':>4} {'chg':>4} {'closed':>6}")
    for o in summary.outcomes:
        r = o.result
        line = f"{o.slug:12} {o.status:17} {r.found:5} {r.new:4} {r.changed:4} {r.closed:6}"
        typer.echo(
            line + (f"  {o.error[:80]}" if o.error and o.status != "skipped_inactive" else "")
        )
    typer.echo(f"Run {summary.run_id}: {summary.status} ({requests} HTTP requests)")
    if summary.status == "failed":
        raise typer.Exit(code=1)


@app.command("enrich")
def enrich_cmd(
    limit: int = typer.Option(50, "--limit", "-n", min=1, help="Maximum postings per run."),
) -> None:
    """Extract structured facts from new or changed postings with the configured LLM."""
    settings = get_settings()
    try:
        provider = create_provider(settings)
    except MissingApiKeyError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    if provider is None:
        typer.echo("LLM_PROVIDER=none: enrichment is switched off, nothing to do.")
        return
    taxonomy = load_taxonomy(settings.config_dir / "skills.yaml")
    try:
        summary = run_enrich(
            settings.database_url,
            provider,
            taxonomy,
            limit=limit,
            max_chars=settings.enrich_max_chars,
        )
    except psycopg.OperationalError as exc:
        raise _db_unreachable(exc) from exc
    finally:
        provider.close()

    remaining = summary.pending_before - summary.enriched
    typer.echo(
        f"Run {summary.run_id}: {summary.status} with {summary.model} - "
        f"{summary.enriched} enriched, {summary.failed} invalid answers, "
        f"{summary.skills_linked} skills linked, {max(remaining, 0)} still pending, "
        f"{provider.request_count} LLM requests."
    )
    if summary.new_unmapped:
        typer.echo("Unmapped skills (add to config/skills.yaml?): " + ", ".join(
            sorted(summary.new_unmapped)[:20]))  # fmt: skip
    if summary.stopped_reason:
        typer.secho(f"Stopped early: {summary.stopped_reason}", fg=typer.colors.YELLOW, err=True)
    if summary.status == "failed":
        raise typer.Exit(code=1)


@sources_app.command("check")
def sources_check_cmd() -> None:
    """Check robots.txt for the endpoints of every configured company (one request per host)."""
    settings = get_settings()
    companies = load_companies(settings.config_dir / "companies.yaml")
    with _client(settings) as client:
        for company in companies:
            source = company.source
            if isinstance(source, GreenhouseConfig):
                url = f"https://boards-api.greenhouse.io/v1/boards/{source.board_token}/jobs"
            elif isinstance(source, EightfoldConfig):
                url = f"https://{source.host}/api/pcsx/search"
            elif isinstance(source, WorkdayConfig):
                url = f"{source.base_url}/wday/cxs/{source.tenant}/{source.site}/jobs"
            try:
                client.ensure_allowed(url)
                verdict = "allowed"
            except SourceError as exc:
                verdict = f"NOT allowed ({type(exc).__name__})"
            except Exception as exc:  # report and continue with the next company
                verdict = f"check failed ({type(exc).__name__})"
            state = "active" if company.active else "inactive"
            typer.echo(f"{company.slug:12} {state:8} robots.txt: {verdict:30} {url}")
