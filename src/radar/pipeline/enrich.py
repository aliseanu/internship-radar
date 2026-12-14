"""The `enrich` stage: extract structured facts from new or changed postings with an LLM.

Design rules:

* **Only what is new.** A posting is sent to the LLM once per (text hash, model, prompt version).
* **Never trust the model.** Every answer is validated with the Pydantic `Extraction` schema;
  an invalid answer is logged and skipped, nothing half-valid is stored.
* **One posting = one transaction.** A crash after 30 postings keeps those 30.
* **Stop early instead of burning quota.** A 429/auth error stops the run at once; so do three
  invalid answers in a row (usually a wrong model name or a broken prompt).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import psycopg
from pydantic import ValidationError

from radar.db import enrichment as db
from radar.db import repository as repo
from radar.filters import is_relevant_title
from radar.llm.base import LLMError, LLMProvider, LLMStopError
from radar.llm.prompts import PROMPT_VERSION, SYSTEM_PROMPT, PostingInput, build_user_prompt
from radar.llm.schema import EXTRACTION_JSON_SCHEMA, Extraction
from radar.skills import Taxonomy
from radar.text import html_to_text

log = logging.getLogger(__name__)

MAX_CONSECUTIVE_FAILURES = 3


@dataclass
class EnrichSummary:
    run_id: int
    status: str
    model: str
    pending_before: int
    enriched: int = 0
    failed: int = 0
    skills_linked: int = 0
    skipped_focus: int = 0  # title outside config/focus.yaml, not sent to the LLM
    new_unmapped: set[str] = field(default_factory=set)
    stopped_reason: str | None = None


def _status(summary: EnrichSummary) -> str:
    if summary.failed == 0 and summary.stopped_reason is None:
        return "ok"
    return "partial" if summary.enriched else "failed"


def run_enrich(
    database_url: str,
    provider: LLMProvider,
    taxonomy: Taxonomy,
    *,
    limit: int,
    max_chars: int,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> EnrichSummary:
    with psycopg.connect(database_url, autocommit=True) as conn:
        with conn.transaction():
            skill_ids = db.sync_skills(conn, taxonomy)
        run_id = repo.start_run(conn, "enrich", now())
        summary = EnrichSummary(
            run_id=run_id,
            status="running",
            model=provider.model_id,
            pending_before=db.count_pending(conn, provider.model_id, PROMPT_VERSION),
        )
        jobs = db.pending_jobs(conn, provider.model_id, PROMPT_VERSION, limit)
        log.info("%d postings pending, enriching up to %d", summary.pending_before, len(jobs))

        consecutive_failures = 0
        for job in jobs:
            if not is_relevant_title(job.title):
                summary.skipped_focus += 1
                continue
            prompt = build_user_prompt(
                PostingInput(
                    title=job.title,
                    company=job.company,
                    locations=job.locations,
                    reference_date=job.reference_date,
                    text=html_to_text(job.description_raw),
                ),
                max_chars,
            )
            try:
                raw = provider.extract_json(SYSTEM_PROMPT, prompt, EXTRACTION_JSON_SCHEMA)
                extraction = Extraction.model_validate(raw)
            except LLMStopError as exc:
                summary.stopped_reason = str(exc)
                log.error("stopping: %s", exc)
                break
            except (LLMError, ValidationError) as exc:
                summary.failed += 1
                consecutive_failures += 1
                log.warning("job %d (%s): invalid answer: %s", job.job_id, job.title, exc)
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    summary.stopped_reason = (
                        f"{MAX_CONSECUTIVE_FAILURES} invalid answers in a row; check model/prompt"
                    )
                    log.error("stopping: %s", summary.stopped_reason)
                    break
                continue

            consecutive_failures = 0
            with conn.transaction():
                saved = db.save_enrichment(
                    conn,
                    job_id=job.job_id,
                    description_hash=job.description_hash,
                    model=provider.model_id,
                    prompt_version=PROMPT_VERSION,
                    extraction=extraction,
                    raw_json=raw,
                    taxonomy=taxonomy,
                    skill_ids=skill_ids,
                    extracted_at=now(),
                )
            summary.enriched += 1
            summary.skills_linked += saved.skills
            summary.new_unmapped.update(saved.unmapped)
            log.info(
                "job %d: %s / %s, %d skills", job.job_id, extraction.job_kind,
                extraction.topic, saved.skills,
            )  # fmt: skip

        summary.status = _status(summary)
        repo.finish_run(conn, run_id, summary.status)
    return summary
