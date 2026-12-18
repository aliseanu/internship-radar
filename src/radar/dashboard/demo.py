"""Synthetic demo data for the dashboard: invented companies, no real applications or mails.

Used by the tests and for screenshots: `uv run python -m radar.dashboard.demo DATABASE_URL`
fills an empty, migrated database (never the real one: it refuses a database that already has
applications).
"""

import random
import sys
from datetime import UTC, date, datetime, time, timedelta

import psycopg

from radar.db.repository import Conn

TODAY = date.today()

# company, title, location, status, applied days ago, appointment in days, kind, channel
APPLICATIONS = [
    (
        "Nordlicht Analytics GmbH",
        "Werkstudent Data Engineering (m/w/d)",
        "Köln",
        "interview_einladung",
        20,
        3,
        "Video-Interview",
        "Karriereseite",
    ),
    (
        "Bergwerk Software AG",
        "Praktikum AI Engineering",
        "Düsseldorf",
        "eingangsbestaetigung",
        9,
        None,
        "",
        "Workday",
    ),
    (
        "Rheinblick Consulting",
        "Praktikant Digital Strategy (w/m/d)",
        "Köln",
        "in_pruefung",
        30,
        None,
        "",
        "LinkedIn",
    ),
    (
        "Kiefer & Partner",
        "Werkstudent Cloud Operations",
        "Bonn",
        "absage",
        41,
        None,
        "",
        "Karriereseite",
    ),
    (
        "Sternwarte Robotics SE",
        "Praktikum Machine Learning",
        "München",
        "beworben",
        2,
        None,
        "",
        "StepStone",
    ),
    (
        "Hafenkran Logistik",
        "Praktikum Business Intelligence",
        "Hamburg",
        "zusage",
        50,
        12,
        "Vertragsunterlagen",
        "Karriereseite",
    ),
    (
        "Lindenhof Data Labs",
        "Werkstudent Analytics Engineering",
        "Remote",
        "rueckfrage",
        15,
        None,
        "",
        "Personio",
    ),
    ("Mühlbach Systems", "Praktikum Product Management", "Köln", "gefunden", None, None, "", ""),
]


# Many more invented entries, so screenshots show what the tool is for. Fixed seed: the same
# data on every run (tests and screenshots stay stable).
_PARTS_A = (
    "Rhein", "Elbe", "Nord", "Süd", "Ost", "Kranich", "Falken", "Linden", "Eichen", "Ahorn",
    "Brücken", "Hafen", "Turm", "Quell", "Stern", "Wolken", "Funken", "Blau", "Grün", "Silber",
)  # fmt: skip
_PARTS_B = (
    "data", "soft", "logic", "werk", "labs", "cloud", "metrics", "tech", "systems", "analytics",
)  # fmt: skip
_FORMS = ("GmbH", "AG", "SE", "GmbH & Co. KG")
_TITLES = (
    "Praktikum Data Science", "Werkstudent Data Engineering", "Praktikum Machine Learning",
    "Werkstudent Business Intelligence", "Praktikum Software Engineering",
    "Werkstudent IT-Beratung",
    "Praktikum Product Management", "Werkstudent Cloud Engineering", "Praktikum AI Engineering",
    "Werkstudent Prozessautomatisierung", "Praktikum Data Analytics", "Werkstudent SAP",
    "Praktikum IT Security", "Werkstudent Backend (Python)", "Praktikum Digital Strategy",
)  # fmt: skip
_CITIES = (
    "Köln", "Köln", "Köln", "Düsseldorf", "Bonn", "Leverkusen", "Essen", "Berlin", "München",
    "Hamburg", "Frankfurt", "Remote",
)  # fmt: skip
_CHANNELS = ("Karriereseite", "LinkedIn", "Workday", "Personio", "StepStone", "Empfehlung")
# status, weight, appointment kind
_STATUS_MIX = (
    ("beworben", 12, ""), ("eingangsbestaetigung", 14, ""), ("in_pruefung", 6, ""),
    ("rueckfrage", 2, ""), ("interview_einladung", 5, "Interview"), ("zusage", 1, ""),
    ("absage", 9, ""), ("zurueckgezogen", 1, ""), ("gefunden", 6, ""),
)  # fmt: skip


_QUESTIONS = (
    "Bitte Notenspiegel und Immatrikulationsbescheinigung nachreichen",
    "Terminvorschlag für ein Telefonat bestätigen",
    "Frühesten Starttermin und Wochenstunden nennen",
)


def _company_names(rng: random.Random, count: int) -> list[str]:
    names: set[str] = set()
    while len(names) < count:
        names.add(f"{rng.choice(_PARTS_A)}{rng.choice(_PARTS_B)} {rng.choice(_FORMS)}")
    return sorted(names)


def _generated_applications() -> list[tuple[str, str, str, str, int | None, int | None, str, str]]:
    rng = random.Random(42)  # noqa: S311 - demo data, not security
    statuses = [s for s, weight, _ in _STATUS_MIX for _ in range(weight)]
    kinds = {s: kind for s, _, kind in _STATUS_MIX}
    rows = []
    for name in _company_names(rng, 48):
        status = rng.choice(statuses)
        ago = None if status == "gefunden" else rng.randint(4, 75)
        appt = rng.randint(1, 20) if status == "interview_einladung" else None
        rows.append(
            (
                name,
                f"{rng.choice(_TITLES)} (m/w/d)",
                rng.choice(_CITIES),
                status,
                ago,
                appt,
                kinds[status],
                "" if status == "gefunden" else rng.choice(_CHANNELS),
            )
        )
    return rows


def seed(conn: Conn) -> None:
    existing = conn.execute("SELECT count(*) FROM applications").fetchone()
    if existing and existing[0]:
        raise RuntimeError(
            "database already has applications: demo data only goes into an empty one"
        )
    now = datetime.now(UTC)
    with conn.transaction():
        for index, (company, title, place, status, ago, appt, kind, channel) in enumerate(
            APPLICATIONS + _generated_applications()
        ):
            applied = TODAY - timedelta(days=ago) if ago is not None else None
            row = conn.execute(
                """
                INSERT INTO applications (company_name, title, location, status, applied_on,
                    deadline, channel, sender_domain, link, note, appointment_date,
                    appointment_time, appointment_kind, created_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
                """,
                (
                    company,
                    title,
                    place,
                    status,
                    applied,
                    TODAY + timedelta(days=10 + index % 20) if status == "gefunden" else None,
                    channel,
                    company.split()[0].lower() + ".example",
                    "https://example.com/stelle",
                    "Ansprechpartnerin war freundlich" if index == 0 else "",
                    TODAY + timedelta(days=appt) if appt else None,
                    time(14, 0) if appt else None,
                    kind,
                    "mail" if company.startswith("Lindenhof") else "manual",  # one automatic
                ),
            ).fetchone()
            assert row is not None  # noqa: S101 - RETURNING always yields a row
            app_id = row[0]
            if applied is None:
                continue
            conn.execute(
                "INSERT INTO application_events (application_id, occurred_on, status, source) "
                "VALUES (%s, %s, 'beworben', 'manual')",
                (app_id, applied),
            )
            if status in ("beworben", "zurueckgezogen"):  # no mail for these
                continue
            gmail_id = f"demo-{index}"
            received = now - timedelta(hours=5 if index in (0, 1) else 24 * ((ago or 0) // 2 + 2))
            conn.execute(
                """
                INSERT INTO mail_messages (gmail_id, received_at, sender_domain, subject, outcome,
                    is_application_mail, status, company, reason, question_summary, model,
                    duration_ms, application_id)
                VALUES (%s, %s, %s, %s, 'classified', true, %s, %s, %s, %s, 'demo', 12000, %s)
                """,
                (
                    gmail_id,
                    received,
                    company.split()[0].lower() + ".example",
                    f"Ihre Bewerbung: {title}",
                    "eingangsbestaetigung" if status == "in_pruefung" else status,
                    company,
                    "Erfundene Demo-Mail.",
                    _QUESTIONS[index % len(_QUESTIONS)] if status == "rueckfrage" else None,
                    app_id,
                ),
            )
            conn.execute(
                "INSERT INTO application_events (application_id, occurred_on, status, note, "
                "source, gmail_id, created_at) VALUES (%s, %s, %s, %s, 'mail', %s, %s)",
                (app_id, received.date(), status, "Erfundene Demo-Mail.", gmail_id, received),
            )
            if status == "rueckfrage":
                conn.execute(
                    "INSERT INTO application_questions (application_id, gmail_id, "
                    "previous_status, opened_at) VALUES (%s, %s, 'eingangsbestaetigung', %s)",
                    (app_id, gmail_id, received),
                )
        conn.execute(
            """
            INSERT INTO mail_messages (gmail_id, received_at, sender_domain, subject, outcome,
                is_application_mail, status, company, reason, model, duration_ms)
            VALUES ('demo-x', %s, 'unbekannt.example', 'Danke für Ihr Interesse', 'classified',
                    true, 'eingangsbestaetigung', 'Unbekannt GmbH',
                    'Eingangsbestätigung einer Firma ohne Eintrag.', 'demo', 9000)
            """,
            (now - timedelta(days=1),),
        )
        for command, hours, state in (
            ("mail", 3, "ok"),
            ("fetch", 20, "ok"),
            ("match", 19, "partial"),
        ):
            conn.execute(
                "INSERT INTO runs (command, started_at, finished_at, status) "
                "VALUES (%s, %s, %s, %s)",
                (command, now - timedelta(hours=hours), now - timedelta(hours=hours - 1), state),
            )
        _seed_postings(conn)


_SKILLS = (
    "Python", "SQL", "Kubernetes", "React", "TypeScript", "Spark", "Azure", "AWS", "Power BI",
    "Docker", "Java", "Tableau", "PyTorch", "SAP", "Go",
)  # fmt: skip
_WISHES = ("Ort", "Vollzeit", "Start vor 02/2027", "Abschlussarbeit")


def _generated_postings() -> list[tuple[str, str, str, str, float, bool, list[str], list[str]]]:
    rng = random.Random(7)  # noqa: S311 - demo data, not security
    companies = _company_names(rng, 14)
    rows = []
    for _ in range(56):
        score = round(rng.betavariate(2.2, 2.0), 2)
        rating = "strong" if score >= 0.75 else "partial" if score >= 0.45 else "weak"
        fits = rng.random() > 0.22
        missing = rng.sample(_SKILLS, 0 if rating == "strong" else rng.randint(1, 3))
        rows.append(
            (
                rng.choice(companies),
                f"{rng.choice(_TITLES)} (m/w/d)",
                rng.choice(_CITIES),
                rating,
                score,
                fits,
                missing,
                [] if fits else [rng.choice(_WISHES)],
            )
        )
    return rows


def _seed_postings(conn: Conn) -> None:
    demo = "Demo Tech GmbH"
    postings = [
        (demo, "Praktikum Data Science", "Köln", "strong", 0.86, True, [], []),
        (demo, "Werkstudent MLOps", "Berlin", "partial", 0.58, True, ["Kubernetes"], []),
        (demo, "Praktikum Frontend", "Köln", "weak", 0.21, True, ["React", "TypeScript"], []),
        (demo, "Werkstudent Data (Vollzeit)", "Frankfurt", "strong", 0.8, False, [], ["Vollzeit"]),
        *_generated_postings(),
    ]
    company_ids: dict[str, int] = {}
    now = datetime.now(UTC)
    for i, (name, title, city, rating, score, fits, missing, violations) in enumerate(postings):
        if name not in company_ids:
            row = conn.execute(
                "INSERT INTO companies (slug, name, source_type) VALUES (%s, %s, %s) RETURNING id",
                (f"demo-{len(company_ids)}", name, ("greenhouse", "workday", "eightfold")[i % 3]),
            ).fetchone()
            assert row is not None  # noqa: S101 - RETURNING always yields a row
            company_ids[name] = row[0]
        job = conn.execute(
            "INSERT INTO jobs (company_id, external_id, title, url, first_seen_at) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (
                company_ids[name],
                f"demo-{i}",
                title,
                f"https://example.com/jobs/{i}",
                now - timedelta(days=i % 23, hours=i + 1),
            ),
        ).fetchone()
        assert job is not None  # noqa: S101 - RETURNING always yields a row
        conn.execute(
            "INSERT INTO job_locations (job_id, raw, city, country) VALUES (%s, %s, %s, 'DE')",
            (job[0], city, city),
        )
        enrichment = conn.execute(
            "INSERT INTO job_enrichment (job_id, description_hash, model, prompt_version, "
            "raw_json) VALUES (%s, 'demo', 'demo', 1, '{}') RETURNING id",
            (job[0],),
        ).fetchone()
        assert enrichment is not None  # noqa: S101 - RETURNING always yields a row
        conn.execute(
            """
            INSERT INTO profile_matches (job_id, profile_id, profile_version, enrichment_id,
                missing_must, rating, explanation, fits_wishes, wish_violations, score)
            VALUES (%s, 'demo', 'demo', %s, %s, %s, 'Demo.', %s, %s, %s)
            """,
            (job[0], enrichment[0], missing, rating, fits, violations, score),
        )
    # One application comes from the radar: the shared database links both.
    conn.execute(
        "UPDATE applications SET job_id = (SELECT min(id) FROM jobs) "
        "WHERE company_name = 'Nordlicht Analytics GmbH'"
    )


if __name__ == "__main__":
    with psycopg.connect(sys.argv[1], autocommit=True) as connection:
        seed(connection)
    print("demo data written")
