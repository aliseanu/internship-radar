"""Read-only dashboard: your applications in the look of the old artifact, plus the radar matches.

Server-rendered HTML (FastAPI + Jinja2), no JavaScript framework and no external requests
(fonts, CDNs), so it also works offline in the home network. The database session is opened
read-only (`default_transaction_read_only`): even a bug in a page cannot change data. When the
page is reachable from other devices, HTTP Basic auth with DASHBOARD_PASSWORD protects it.
"""

import secrets
from collections import Counter
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from radar.dashboard import queries as q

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


def create_app(
    database_url: str, *, password: str | None = None, profile: str | None = None
) -> FastAPI:
    app = FastAPI(title="Praktikums-Radar", docs_url=None, redoc_url=None, openapi_url=None)
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters["d"] = _fmt_date
    templates.env.globals.update(label=q.STATUS_LABEL, color=q.STATUS_COLOR)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    basic = HTTPBasic(auto_error=False, realm="Praktikums-Radar")

    def check_password(
        credentials: Annotated[HTTPBasicCredentials | None, Depends(basic)],
    ) -> None:
        if password is None:
            return
        given = credentials.password.encode() if credentials else b""
        if not secrets.compare_digest(given, password.encode()):
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                headers={"WWW-Authenticate": 'Basic realm="Praktikums-Radar"'},
            )

    def connection() -> Iterator[psycopg.Connection[tuple[Any, ...]]]:
        # Read-only session: the dashboard can never change data.
        with psycopg.connect(
            database_url, autocommit=True, options="-c default_transaction_read_only=on"
        ) as conn:
            yield conn

    Conn = Annotated[psycopg.Connection[tuple[Any, ...]], Depends(connection)]
    auth = [Depends(check_password)]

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

    return app
