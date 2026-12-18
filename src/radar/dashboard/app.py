"""Dashboard: your applications in the look of the old artifact, plus the radar matches.

Server-rendered HTML (FastAPI + Jinja2), no JavaScript framework and no external requests
(fonts, CDNs), so it also works offline in the home network. Pages read through a read-only
session (`default_transaction_read_only`): a bug in a page cannot change data. Only the form
routes (enter, correct, delete an application created by a mail) get a writing session, and only
for the statements in `writes.py`. When the page is reachable from other devices, HTTP Basic
auth with DASHBOARD_PASSWORD protects it; every form carries a secret token and the browser's
Origin is checked, so another web site cannot send forms in your name (CSRF).
"""

import secrets
from collections import Counter
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from radar.dashboard import queries as q
from radar.dashboard import writes
from radar.dashboard.edit import MAX_BODY, parse_form, read_status, validate

HERE = Path(__file__).parent
WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")

#: Sheet tabs at the bottom of the applications table: name -> filter.
TABS: dict[str, str] = {
    "alle": "Alle",
    "offen": "Offen",
    "interview": "Interview",
    "geplant": "Merkliste",
    "beendet": "Beendet",
}


CLOSE_REASONS: dict[str, Literal["beantwortet", "irrelevant"]] = {
    "beantwortet": "beantwortet",
    "irrelevant": "irrelevant",
}


def _tab_filter(tab: str, app: q.Application) -> bool:
    if tab == "offen":
        return app.is_open
    if tab == "interview":
        return app.status in {"interview_einladung", "zusage"}
    if tab == "geplant":
        return app.status == "gefunden"
    if tab == "beendet":
        return app.status in {"absage", "zurueckgezogen"}
    return app.status != "gefunden"  # "alle": the applications sent, the wish list has its tab


SORTS: dict[str, str] = {
    "bewegung": "Letzte Bewegung",
    "termin": "Termin / Frist",
    "beworben": "Beworben am",
    "firma": "Firma A-Z",
    "status": "Status",
}


def _sorted(apps: list[q.Application], sort: str, today: date) -> list[q.Application]:
    far = date.max
    keys = {
        "termin": lambda a: (a.next_date(today) or far, a.company.lower()),
        "beworben": lambda a: (-(a.applied_on or date.min).toordinal(), a.company.lower()),
        "firma": lambda a: (a.company.lower(), a.title.lower()),
        "status": lambda a: (list(q.STATUS_LABEL).index(a.status), a.company.lower()),
    }
    if sort in keys:
        return sorted(apps, key=keys[sort])
    return sorted(apps, key=lambda a: (-(a.last_move or date.min).toordinal(), a.company.lower()))


def _fmt_date(value: date | datetime | None, weekday: bool = False) -> str:
    if value is None:
        return ""
    day = value.date() if isinstance(value, datetime) else value
    text = f"{day:%d.%m.%Y}"
    return f"{WEEKDAYS[day.weekday()]} {text}" if weekday else text


def _form_values(a: q.Application) -> dict[str, str]:
    def iso(value: date | None) -> str:
        return value.isoformat() if value else ""

    return {
        "firma": a.company,
        "stelle": a.title,
        "status": a.status,
        "beworben": iso(a.applied_on),
        "frist": iso(a.deadline),
        "ort": a.location,
        "ueber": a.channel,
        "link": a.link,
        "notiz": a.note,
        "termin_datum": iso(a.appointment_date),
        "termin_zeit": a.appointment_time.strftime("%H:%M") if a.appointment_time else "",
        "termin_art": a.appointment_kind,
    }


def create_app(
    database_url: str, *, password: str | None = None, profile: str | None = None
) -> FastAPI:
    app = FastAPI(title="Internship Radar", docs_url=None, redoc_url=None, openapi_url=None)
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters["d"] = _fmt_date
    templates.env.globals.update(label=q.STATUS_LABEL, color=q.STATUS_COLOR)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    basic = HTTPBasic(auto_error=False, realm="Internship Radar")

    def check_password(
        credentials: Annotated[HTTPBasicCredentials | None, Depends(basic)],
    ) -> None:
        if password is None:
            return
        given = credentials.password.encode() if credentials else b""
        if not secrets.compare_digest(given, password.encode()):
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                headers={"WWW-Authenticate": 'Basic realm="Internship Radar"'},
            )

    def connection() -> Iterator[psycopg.Connection[tuple[Any, ...]]]:
        # Read-only session: no page can change data.
        with psycopg.connect(
            database_url, autocommit=True, options="-c default_transaction_read_only=on"
        ) as conn:
            yield conn

    def writer() -> Iterator[psycopg.Connection[tuple[Any, ...]]]:
        # Only for the form routes; every change runs in its own transaction (writes.py).
        with psycopg.connect(database_url, autocommit=True) as conn:
            yield conn

    # Changes with every start; a form opened before a restart has to be reloaded.
    csrf_token = secrets.token_urlsafe(32)
    templates.env.globals["csrf"] = csrf_token

    async def checked_form(request: Request) -> dict[str, str]:
        source = request.headers.get("origin") or request.headers.get("referer")
        if source and urlsplit(source).netloc != request.headers.get("host", ""):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Formular von einer fremden Seite.")
        body = await request.body()
        if len(body) > MAX_BODY:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE)
        form = parse_form(body)
        if not secrets.compare_digest(form.get("csrf", "").encode(), csrf_token.encode()):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "Formular abgelaufen: Seite neu laden und nochmal."
            )
        return form

    Conn = Annotated[psycopg.Connection[tuple[Any, ...]], Depends(connection)]
    Writer = Annotated[psycopg.Connection[tuple[Any, ...]], Depends(writer)]
    Form = Annotated[dict[str, str], Depends(checked_form)]
    auth = [Depends(check_password)]

    def form_page(
        request: Request,
        conn: psycopg.Connection[tuple[Any, ...]],
        values: dict[str, str],
        errors: list[str],
        application_id: int | None = None,
        code: int = 200,
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "application_form.html",
            {
                "v": values,
                "errors": errors,
                "application_id": application_id,
                "runs": q.last_runs(conn),
            },
            status_code=code,
        )

    def see(url: str) -> RedirectResponse:
        return RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)

    @app.get("/health", response_class=PlainTextResponse)
    def health() -> str:
        return "ok"

    @app.get("/", response_class=HTMLResponse, dependencies=auth)
    def applications_page(
        request: Request, conn: Conn, tab: str = "alle", sort: str = "bewegung"
    ) -> HTMLResponse:
        today = date.today()
        apps = q.applications(conn)
        counts = Counter(a.status for a in apps)
        sent = [a for a in apps if a.status != "gefunden"]
        upcoming = sorted(
            (a for a in apps if a.next_date(today)), key=lambda a: a.next_date(today) or today
        )[:8]
        tab = tab if tab in TABS else "alle"
        rows = _sorted([a for a in apps if _tab_filter(tab, a)], sort, today)
        tab_counts = {t: sum(_tab_filter(t, a) for a in apps) for t in TABS}
        return templates.TemplateResponse(
            request,
            "applications.html",
            {
                "today": today,
                "rows": rows,
                "upcoming": upcoming,
                "tab": tab,
                "tabs": TABS,
                "tab_counts": tab_counts,
                "sort": sort,
                "sorts": SORTS,
                "figures": [
                    ("Beworben", len(sent)),
                    ("Offen", sum(a.is_open for a in apps)),
                    ("Bestätigt", counts["eingangsbestaetigung"]),
                    ("Interview", counts["interview_einladung"]),
                    ("Zusage", counts["zusage"]),
                    ("Absage", counts["absage"]),
                    ("Merkliste", counts["gefunden"]),
                ],
                "new_count": sum(a.changed_recently for a in apps),
                "questions": q.open_questions(conn),
                "unassigned": q.unassigned_mails(conn),
                "runs": q.last_runs(conn),
            },
        )

    @app.get("/bewerbung/{application_id}", response_class=HTMLResponse, dependencies=auth)
    def application_page(request: Request, conn: Conn, application_id: int) -> HTMLResponse:
        app_row = q.application(conn, application_id)
        if app_row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        return templates.TemplateResponse(
            request,
            "application.html",
            {
                "a": app_row,
                "today": date.today(),
                "events": q.events(conn, application_id),
                "mails": q.mails_of(conn, application_id),
                "question": q.open_questions(conn).get(application_id),
                "runs": q.last_runs(conn),
            },
        )

    @app.get("/stellen", response_class=HTMLResponse, dependencies=auth)
    def postings_page(request: Request, conn: Conn, alle: bool = False) -> HTMLResponse:
        profile_id = q.match_profile(conn, profile)
        rows = q.postings(conn, profile_id) if profile_id else []
        shown = rows if alle else [r for r in rows if r.fits_wishes]
        return templates.TemplateResponse(
            request,
            "postings.html",
            {
                "profile_id": profile_id,
                "rows": shown,
                "all": alle,
                "total": len(rows),
                "fitting": sum(r.fits_wishes for r in rows),
                "strong": sum(r.rating == "strong" and r.fits_wishes for r in rows),
                "runs": q.last_runs(conn),
            },
        )

    @app.get("/neu", response_class=HTMLResponse, dependencies=auth)
    def new_page(request: Request, conn: Conn) -> HTMLResponse:
        values = {"status": "beworben", "beworben": date.today().isoformat()}
        return form_page(request, conn, values, [])

    @app.post("/neu", response_class=HTMLResponse, dependencies=auth)
    def new_save(request: Request, conn: Conn, db: Writer, form: Form) -> Any:
        entry, errors = validate(form)
        if entry is None:
            return form_page(request, conn, form, errors, code=422)
        return see(f"/bewerbung/{writes.create(db, entry, date.today())}")

    @app.get(
        "/bewerbung/{application_id}/bearbeiten", response_class=HTMLResponse, dependencies=auth
    )
    def edit_page(request: Request, conn: Conn, application_id: int) -> HTMLResponse:
        a = q.application(conn, application_id)
        if a is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        return form_page(request, conn, _form_values(a), [], application_id)

    @app.post(
        "/bewerbung/{application_id}/bearbeiten", response_class=HTMLResponse, dependencies=auth
    )
    def edit_save(request: Request, conn: Conn, db: Writer, form: Form, application_id: int) -> Any:
        entry, errors = validate(form)
        if entry is None:
            return form_page(request, conn, form, errors, application_id, code=422)
        if not writes.update(db, application_id, entry, date.today()):
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        return see(f"/bewerbung/{application_id}")

    @app.post("/bewerbung/{application_id}/status", dependencies=auth)
    def status_save(db: Writer, form: Form, application_id: int) -> RedirectResponse:
        new = read_status(form.get("status", ""))
        if new is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unbekannter Status.")
        if not writes.set_status(
            db, application_id, new, form.get("notiz", "")[:300], date.today()
        ):
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        return see(f"/bewerbung/{application_id}")

    @app.post("/bewerbung/{application_id}/rueckfrage", dependencies=auth)
    def question_close(db: Writer, form: Form, application_id: int) -> RedirectResponse:
        reason = CLOSE_REASONS.get(form.get("grund", ""))
        if reason is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unbekannter Grund.")
        if writes.close_question(db, application_id, reason, date.today()) is None:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Diese Bewerbung hat keine offene Rückfrage."
            )
        # Back to the page the button was on; only these two targets (no open redirect).
        return see("/" if form.get("zurueck") == "liste" else f"/bewerbung/{application_id}")

    @app.post("/bewerbung/{application_id}/loeschen", dependencies=auth)
    def delete(db: Writer, form: Form, application_id: int) -> RedirectResponse:
        if not writes.delete_created_by_mail(db, application_id):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Nur automatisch angelegte Bewerbungen können gelöscht werden.",
            )
        return see("/")

    return app
