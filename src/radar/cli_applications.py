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
    _print_overview(rows)


def _print_overview(rows: list[app_db.ApplicationRow]) -> None:
    """One line per application; `NEU` marks a change by a mail in the last 24 hours."""
    typer.echo(f"     {'status':21} {'changed':10}  application")
    for r in rows:
        changed = r.last_change.isoformat() if r.last_change else ""
        title = f" - {r.title}" if r.title else ""
        line = f"{'NEU' if r.changed_recently else '':4} {r.status:21} {changed:10}  "
        line += f"{r.company_name}{title}"
        typer.secho(
            line, bold=r.changed_recently, fg=typer.colors.GREEN if r.changed_recently else None
        )
        if r.appointment:
            typer.echo(f"{'':39}Termin: {r.appointment}")


# ---------------------------------------------------------------------------------------------
# radar mail ...
# ---------------------------------------------------------------------------------------------

mail_app = typer.Typer(
    help="Application mails: Gmail (read-only) + local model.", no_args_is_help=True
)

REFERENCE_CSV = PROJECT_ROOT / "referenz" / "referenz.csv"
REFERENCE_REPORT = PROJECT_ROOT / "referenz" / "bericht.md"


@mail_app.command("login")
def login_cmd() -> None:
    """Log in to Gmail once (browser window, read-only permission). Stores secrets/token.json."""
    from radar.mail.gmail import GmailAuthError, load_credentials

    settings = get_settings()
    try:
        load_credentials(
            settings.gmail_credentials_file, settings.gmail_token_file, interactive=True
        )
    except GmailAuthError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(f"Gmail login stored in {settings.gmail_token_file} (read-only).")


@mail_app.command("check")
def check_cmd(
    limit: int = typer.Option(500, "--limit", min=1, help="Max mails to look at in one run."),
) -> None:
    """Daily run: new application mails since the last run -> local model -> your applications.

    Read-only on Gmail. Mail contents go only to LLM_PROVIDER_MAIL (local Ollama by default);
    the database keeps subject, sender domain and the model's answer, never the mail body.
    """
    from datetime import UTC, datetime

    from radar.llm import CloudNotAllowedError, create_provider
    from radar.mail.gmail import GmailAuthError, GmailReader, load_credentials
    from radar.mail.prefilter import load_rules
    from radar.pipeline.mail_check import run_mail_check

    settings = get_settings()
    try:
        provider = create_provider(settings, "mail")
        creds = load_credentials(
            settings.gmail_credentials_file, settings.gmail_token_file, interactive=False
        )
    except (CloudNotAllowedError, GmailAuthError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    if provider is None:
        typer.secho("LLM_PROVIDER_MAIL=none: nothing to do.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)

    def progress(number: int, total: int) -> None:
        typer.echo(f"  mail {number}/{total}")

    reader = GmailReader(creds)
    try:
        with _connect() as conn:
            summary = run_mail_check(
                conn,
                reader,
                provider,
                load_rules(settings.config_dir / "mail.yaml"),
                now=datetime.now(UTC),
                first_run_days=settings.mail_first_run_days,
                max_chars=settings.mail_max_chars,
                limit=limit,
                on_mail=progress,
            )
            rows = app_db.overview(conn)
    except GmailAuthError as exc:
        typer.secho(f"Gmail: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    finally:
        reader.close()
        provider.close()

    s = summary
    typer.echo(
        f"\nMails since {s.since.astimezone():%Y-%m-%d %H:%M}: {s.found} found, "
        f"{s.already_known} already handled, {s.skipped} skipped by the pre-filter, "
        f"{s.classified} judged by the model ({s.average_seconds:.1f} s each), {s.failed} failed."
    )
    typer.echo(
        f"Application mails: {s.application_mails}, {s.created} created a new application, "
        f"{s.unassigned} could not be assigned (nothing changed for those)."
    )
    if s.changes:
        typer.secho("\nChanges:", bold=True)
        for ch in s.changes:
            title = f" - {ch.title}" if ch.title else ""
            what = f"{ch.old} -> {ch.new}" if ch.old != ch.new else ch.new
            if ch.created:
                what = f"NEW (from mail) -> {ch.new}"
            appt = f", Termin {ch.appointment.day}" if ch.appointment else ""
            if ch.appointment and ch.appointment.at:
                appt += f" {ch.appointment.at:%H:%M}"
            typer.secho(f"  {ch.company_name}{title}: {what}{appt}", fg=typer.colors.GREEN)
    else:
        typer.echo("\nNo changes.")
    typer.echo("")
    _print_overview(rows)
    if s.stopped:
        typer.secho(f"\nStopped early: {s.stopped}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1)


@mail_app.command("reference-template")
def reference_template_cmd() -> None:
    """Create referenz/referenz.csv from your imported applications (never overwrites)."""
    from radar.mail.reference import EXPECTABLE, write_template

    if REFERENCE_CSV.exists():
        typer.echo(f"{REFERENCE_CSV} already exists; not overwritten.")
        raise typer.Exit
    with _connect() as conn:
        rows = [(r.company_name, r.title) for r in app_db.overview(conn)]
    write_template(REFERENCE_CSV, rows)
    typer.echo(
        f"Created {REFERENCE_CSV} with {len(rows)} rows. Fill in erwarteter_status: "
        + ", ".join(EXPECTABLE)
    )


@mail_app.command("test")
def test_cmd(
    days: int = typer.Option(90, "--days", min=1, help="How far back to search."),
    per_company: int = typer.Option(40, "--per-company", min=1, help="Max mails per company."),
    change: str = typer.Option("", "--change", help="What changed since the last round."),
) -> None:
    """Reference test against referenz/referenz.csv; writes referenz/bericht.md.

    Read-only: no mail is changed and nothing is written to the database. Mail contents go only
    to the model configured in LLM_PROVIDER_MAIL (local Ollama by default).
    """
    from collections import Counter
    from datetime import UTC, datetime, timedelta

    from radar.llm import CloudNotAllowedError, LLMStopError, create_provider
    from radar.mail.classify import PROMPT_VERSION, classify
    from radar.mail.gmail import GmailAuthError, GmailReader, load_credentials, search_query
    from radar.mail.message import MailMessage
    from radar.mail.prefilter import load_rules, skip_reason
    from radar.mail.reference import (
        CheckedMail,
        ReferenceReport,
        ReferenceRow,
        company_query,
        format_round,
        load_reference,
        run_reference,
        write_report,
    )

    settings = get_settings()
    try:
        rows = load_reference(REFERENCE_CSV)
    except (OSError, ValueError) as exc:
        typer.secho(f"{exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    if not rows:
        typer.secho("referenz.csv has no rows.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)
    try:
        provider = create_provider(settings, "mail")
        creds = load_credentials(
            settings.gmail_credentials_file, settings.gmail_token_file, interactive=False
        )
    except (CloudNotAllowedError, GmailAuthError) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc
    if provider is None:
        typer.secho("LLM_PROVIDER_MAIL=none: nothing to test.", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)

    rules = load_rules(settings.config_dir / "mail.yaml")
    reader = GmailReader(creds)
    started = datetime.now(UTC)
    after = started - timedelta(days=days)
    counter = {"n": 0}

    def fetch(row: ReferenceRow) -> list[MailMessage]:
        query = search_query(rules.search_terms, after, company_query(row.company))
        ids = reader.search(query, limit=per_company)
        typer.echo(f"{row.company}: {len(ids)} mails found")
        return list(reader.messages(ids))

    def check(message: MailMessage) -> CheckedMail:
        reason = skip_reason(message, rules)
        if reason:
            return CheckedMail(message, skipped=reason)
        counter["n"] += 1
        result = classify(provider, message, max_chars=settings.mail_max_chars)
        typer.echo(f"  mail {counter['n']}: {result.duration_ms / 1000:.1f} s")
        return CheckedMail(message, result=result)

    try:
        outcomes, mails = run_reference(rows, fetch, check)
    except (LLMStopError, GmailAuthError) as exc:
        typer.secho(f"Stopped: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=1) from exc
    finally:
        reader.close()
        provider.close()

    report = ReferenceReport(provider.model_id, PROMPT_VERSION, days, outcomes, mails, started)
    previous = REFERENCE_REPORT.read_text(encoding="utf-8") if REFERENCE_REPORT.exists() else ""
    round_no = previous.count("\n## Runde ") + previous.startswith("## Runde ") + 1
    write_report(REFERENCE_REPORT, format_round(report, round_no, change))

    # Console: only numbers and statuses, no subjects or mail text.
    typer.echo("")
    for index, o in enumerate(outcomes):
        mark = "ok " if o.ok else "XX "
        found, skipped, judged, assigned = o.counts(index)
        typer.echo(
            f"{mark} {o.row.company:20} expected {o.row.expected:21} found {o.detected:21} "
            f"mails {found}, skipped {skipped}, model {judged}, assigned {assigned}"
        )
    # Skip reasons name our own rules from config/mail.yaml, never mail content.
    reasons = Counter(m.skipped for m in mails if m.skipped)
    for reason, n in reasons.most_common():
        typer.echo(f"  skipped {n}x: {reason}")
    typer.echo(
        f"\nRound {round_no}: {sum(o.ok for o in outcomes)}/{len(outcomes)} correct, "
        f"{len(mails)} mails checked ({len(report.classified)} by the model), "
        f"{len(report.false_alarms)} possible false alarms, "
        f"{report.average_seconds:.1f} s per mail. Details: {REFERENCE_REPORT}"
    )
