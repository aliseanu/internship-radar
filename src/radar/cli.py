"""Command line interface: `python -m radar <command>`."""

import logging
from pathlib import Path

import psycopg
import typer

from radar.cli_applications import applications_app, mail_app
from radar.config import EightfoldConfig, GreenhouseConfig, WorkdayConfig, load_companies
from radar.db.migrate import MigrationError, migrate, migration_status
from radar.evaluation import (
    evaluate,
    format_report,
    load_cases,
    load_responses,
    responses_path,
    save_responses,
)
from radar.http import PoliteClient, SourceError
from radar.llm import LLMError, LLMStopError, MissingApiKeyError, create_provider
from radar.llm.prompts import PROMPT_VERSION, SYSTEM_PROMPT, PostingInput, build_user_prompt
from radar.llm.schema import EXTRACTION_JSON_SCHEMA
from radar.pipeline.enrich import run_enrich
from radar.pipeline.fetch import TooSoonError, run_fetch
from radar.pipeline.match import run_match
from radar.profile import default_profile_path, load_profile
from radar.settings import PROJECT_ROOT, Settings, get_settings
from radar.skills import load_taxonomy
from radar.text import html_to_text

app = typer.Typer(
    help="Internship Radar: collect, enrich and match postings; track your applications.",
    no_args_is_help=True,
)
sources_app = typer.Typer(help="Inspect the configured sources.", no_args_is_help=True)
app.add_typer(sources_app, name="sources")
app.add_typer(applications_app, name="applications")
app.add_typer(mail_app, name="mail")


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
    # Its INFO log prints the OAuth redirect including the one-time authorization code.
    logging.getLogger("google_auth_oauthlib").setLevel(logging.WARNING)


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
        f"{summary.skills_linked} skills linked, {summary.skipped_focus} outside focus, "
        f"{max(remaining - summary.skipped_focus, 0)} still pending, "
        f"{provider.request_count} LLM requests."
    )
    if summary.new_unmapped:
        typer.echo("Unmapped skills (add to config/skills.yaml?): " + ", ".join(
            sorted(summary.new_unmapped)[:20]))  # fmt: skip
    if summary.stopped_reason:
        typer.secho(f"Stopped early: {summary.stopped_reason}", fg=typer.colors.YELLOW, err=True)
    if summary.status == "failed":
        raise typer.Exit(code=1)


@app.command("match")
def match_cmd(
    profile_path: str | None = typer.Option(
        None,
        "--profile",
        "-p",
        help="Profile YAML (default: profile/profile.yaml, else the demo profile).",
    ),
    top: int = typer.Option(15, "--top", "-n", min=0, help="How many best matches to list."),
    show_all: bool = typer.Option(
        False, "--all", help="Also list postings that do not fit the wishes."
    ),
) -> None:
    """Rate every open, enriched posting against a profile (locally, without any LLM)."""
    settings = get_settings()
    taxonomy = load_taxonomy(settings.config_dir / "skills.yaml")
    path = Path(profile_path) if profile_path else default_profile_path()
    try:
        profile = load_profile(path, taxonomy)
    except (OSError, ValueError) as exc:
        typer.secho(f"Cannot read profile {path}: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    for warning in profile.warnings:
        typer.secho(f"Profile: {warning}", fg=typer.colors.YELLOW, err=True)
    try:
        summary = run_match(settings.database_url, profile, taxonomy.categories)
    except psycopg.OperationalError as exc:
        raise _db_unreachable(exc) from exc

    ranked = summary.ranked()
    fitting = [r for r in ranked if r.result.fits_wishes]
    counts = {
        k: sum(1 for r in fitting if r.result.rating == k) for k in ("strong", "partial", "weak")
    }
    typer.echo(
        f"Profile '{profile.id}' ({path.name}): {len(ranked)} postings rated, "
        f"{len(fitting)} fit your wishes (strong {counts['strong']}, partial {counts['partial']}, "
        f"weak {counts['weak']})."
    )
    if summary.open_without_enrichment > 0:
        typer.echo(
            f"{summary.open_without_enrichment} open postings are not enriched yet "
            "(run `radar enrich`)."
        )
    shown = (ranked if show_all else fitting)[:top]
    for r in shown:
        mark = "" if r.result.fits_wishes else "  [does not fit wishes]"
        typer.echo(f"\n{r.result.rating:7} {r.result.score:4.0%}  {r.company}: {r.title}{mark}")
        typer.echo(f"        {r.url}")
        typer.echo(f"        {r.result.explanation}")


EVAL_DIR = PROJECT_ROOT / "eval"

STORED_ANSWERS_SQL = """
SELECT e.raw_json
FROM job_enrichment e
JOIN jobs j ON j.id = e.job_id AND e.description_hash = j.current_hash
JOIN companies c ON c.id = j.company_id
WHERE c.slug = %s AND j.external_id = %s AND e.model = %s AND e.prompt_version = %s
ORDER BY e.extracted_at DESC
LIMIT 1
"""

CURRENT_TEXT_SQL = """
SELECT c.name, j.title, coalesce(j.posted_at, v.fetched_at::date), v.description_raw,
       coalesce((SELECT array_agg(l.raw ORDER BY l.id) FROM job_locations l WHERE l.job_id = j.id),
                '{}')
FROM jobs j
JOIN companies c ON c.id = j.company_id
JOIN job_versions v ON v.job_id = j.id AND v.description_hash = j.current_hash
WHERE c.slug = %s AND j.external_id = %s
ORDER BY v.fetched_at DESC
LIMIT 1
"""


def _configured_model_id(settings: Settings) -> str | None:
    if settings.llm_provider == "gemini":
        return f"gemini:{settings.gemini_model}"
    if settings.llm_provider == "ollama":
        return f"ollama:{settings.ollama_model}"
    return None


@app.command("eval")
def eval_cmd(
    model: str | None = typer.Option(
        None, "--model", "-m", help="Model id, e.g. gemini:gemini-3.5-flash-lite (default: .env)."
    ),
    from_db: bool = typer.Option(
        False, "--from-db", help="Record the answers `radar enrich` stored, then score them."
    ),
    live: bool = typer.Option(False, "--live", help="Ask the configured LLM again (16 calls)."),
    show_mistakes: bool = typer.Option(False, "--mistakes", help="List every wrong field."),
) -> None:
    """Score the enrichment against the hand-labelled cases in eval/cases.yaml."""
    settings = get_settings()
    taxonomy = load_taxonomy(settings.config_dir / "skills.yaml")
    cases = load_cases(EVAL_DIR / "cases.yaml")
    model_id = model or _configured_model_id(settings)
    if model_id is None:
        typer.secho("No model given and LLM_PROVIDER=none; use --model.", fg=typer.colors.RED)
        raise typer.Exit(code=2)
    path = responses_path(EVAL_DIR / "responses", model_id)

    if from_db or live:
        provider = create_provider(settings) if live else None
        if live and (provider is None or provider.model_id != model_id):
            typer.secho("--live needs LLM_PROVIDER/model in .env matching --model.", err=True)
            raise typer.Exit(code=2)
        responses: dict[str, dict[str, object]] = {}
        try:
            with psycopg.connect(settings.database_url) as conn:
                for case in cases:
                    if provider is None:
                        row = conn.execute(
                            STORED_ANSWERS_SQL,
                            (case.company, case.external_id, model_id, PROMPT_VERSION),
                        ).fetchone()
                        if row:
                            responses[case.key] = row[0]
                        continue
                    text_row = conn.execute(
                        CURRENT_TEXT_SQL, (case.company, case.external_id)
                    ).fetchone()
                    if text_row is None:
                        continue
                    company, title, ref, raw_html, locations = text_row
                    prompt = build_user_prompt(
                        PostingInput(title, company, list(locations), ref, html_to_text(raw_html)),
                        settings.enrich_max_chars,
                    )
                    try:
                        responses[case.key] = provider.extract_json(
                            SYSTEM_PROMPT, prompt, EXTRACTION_JSON_SCHEMA
                        )
                    except LLMStopError as exc:
                        typer.secho(f"Stopped: {exc}", fg=typer.colors.YELLOW, err=True)
                        break
                    except LLMError as exc:
                        typer.echo(f"{case.key}: invalid answer ({exc})")
        except psycopg.OperationalError as exc:
            raise _db_unreachable(exc) from exc
        finally:
            if provider is not None:
                provider.close()
        save_responses(path, model_id, PROMPT_VERSION, responses)
        typer.echo(
            f"Recorded {len(responses)}/{len(cases)} answers in {path.relative_to(PROJECT_ROOT)}"
        )
    elif not path.exists():
        typer.secho(f"No recorded answers for {model_id}; run with --from-db or --live.", err=True)
        raise typer.Exit(code=2)

    recorded_model, recorded = load_responses(path)
    report = evaluate(cases, recorded, taxonomy, recorded_model)
    typer.echo(format_report(report))
    if show_mistakes:
        for line in report.mistakes:
            typer.echo(f"  - {line}")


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


LOOPBACK = {"127.0.0.1", "localhost", "::1"}


@app.command("dashboard")
def dashboard_cmd(
    host: str | None = typer.Option(None, "--host", help="Default: DASHBOARD_HOST (127.0.0.1)."),
    port: int | None = typer.Option(None, "--port", help="Default: DASHBOARD_PORT (8050)."),
) -> None:
    """Read-only web dashboard: applications and matching postings.

    `--host 0.0.0.0` makes it reachable in the home network; that requires DASHBOARD_PASSWORD
    in .env, because the page shows private application data.
    """
    import uvicorn

    from radar.dashboard.app import create_app

    settings = get_settings()
    host = host or settings.dashboard_host
    port = port or settings.dashboard_port
    password = (
        settings.dashboard_password.get_secret_value() if settings.dashboard_password else None
    )
    if host not in LOOPBACK and not password:
        typer.secho(
            f"Refusing to listen on {host} without DASHBOARD_PASSWORD in .env: the dashboard shows "
            "private data. Set a password or use --host 127.0.0.1.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2)
    web = create_app(settings.database_url, password=password, profile=settings.dashboard_profile)
    where = "this PC only" if host in LOOPBACK else "the home network (password protected)"
    typer.echo(f"Dashboard on http://{host}:{port} ({where}). Stop with Ctrl+C.")
    uvicorn.run(web, host=host, port=port, log_level="warning")


@app.command("mcp")
def mcp_cmd() -> None:
    """MCP server over stdio for AI agents (e.g. Claude Desktop): read-only, postings only.

    Started by the agent, not by hand. It only answers from public posting data; applications,
    mails and the profile are not reachable with its database role.
    """
    from radar.agent.server import build_server

    # stdout carries the protocol; nothing else may be printed there (logging goes to stderr).
    build_server(get_settings().database_url).run("stdio")
