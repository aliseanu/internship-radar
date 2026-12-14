"""Measure the enrichment quality against hand-labelled postings (eval/cases.yaml).

Model answers are recorded in eval/responses/<model>.json, so the score can be recomputed offline
(e.g. in CI) without calling an LLM. New answers come either from the database (what `radar
enrich` stored) or from a live call.
"""

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from radar.llm.schema import Extraction
from radar.skills import Taxonomy

SCALAR_FIELDS = (
    "job_kind", "topic", "language", "remote", "start_asap", "start_date",
    "duration_months_min", "duration_months_max", "deadline",
)  # fmt: skip


@dataclass(frozen=True)
class Case:
    key: str  # "<company slug>/<external id>"
    title: str
    expected: dict[str, Any]  # scalar field -> list of acceptable values
    skills_must: frozenset[str]
    skills_nice: frozenset[str]

    @property
    def company(self) -> str:
        return self.key.split("/", 1)[0]

    @property
    def external_id(self) -> str:
        return self.key.split("/", 1)[1]


def _acceptable(value: Any) -> list[Any]:
    values = value if isinstance(value, list) else [value]
    return [v.isoformat() if isinstance(v, date) else v for v in values]


def load_cases(path: Path) -> list[Case]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    cases = []
    for item in raw["cases"]:
        cases.append(
            Case(
                key=item["key"],
                title=item["title"],
                expected={f: _acceptable(item[f]) for f in SCALAR_FIELDS},
                skills_must=frozenset(item["skills_must"]),
                skills_nice=frozenset(item["skills_nice"]),
            )
        )
    return cases


@dataclass
class FieldScore:
    correct: int = 0
    total: int = 0

    @property
    def accuracy(self) -> float:
        return self.correct / self.total if self.total else 0.0


@dataclass
class EvalReport:
    model: str
    cases: int
    invalid: list[str] = field(default_factory=list)  # keys with an invalid or missing answer
    fields: dict[str, FieldScore] = field(default_factory=dict)
    skills_tp: int = 0
    skills_fp: int = 0
    skills_fn: int = 0
    requirement_correct: int = 0  # among correctly found skills: must/nice also right
    mistakes: list[str] = field(default_factory=list)

    @property
    def precision(self) -> float:
        found = self.skills_tp + self.skills_fp
        return self.skills_tp / found if found else 0.0

    @property
    def recall(self) -> float:
        expected = self.skills_tp + self.skills_fn
        return self.skills_tp / expected if expected else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0

    @property
    def requirement_accuracy(self) -> float:
        return self.requirement_correct / self.skills_tp if self.skills_tp else 0.0


def _value(extraction: Extraction, name: str) -> Any:
    value = getattr(extraction, name)
    return value.isoformat() if isinstance(value, date) else value


def evaluate(
    cases: list[Case], responses: dict[str, dict[str, Any]], taxonomy: Taxonomy, model: str
) -> EvalReport:
    report = EvalReport(model=model, cases=len(cases))
    report.fields = {f: FieldScore() for f in SCALAR_FIELDS}
    for case in cases:
        raw = responses.get(case.key)
        try:
            if raw is None:
                raise ValueError("no answer recorded")
            extraction = Extraction.model_validate(raw)
        except (ValidationError, ValueError):
            report.invalid.append(case.key)
            for score in report.fields.values():
                score.total += 1  # a missing answer counts as wrong everywhere
            report.skills_fn += len(case.skills_must | case.skills_nice)
            continue

        for name, score in report.fields.items():
            score.total += 1
            got = _value(extraction, name)
            if got in case.expected[name]:
                score.correct += 1
            else:
                report.mistakes.append(
                    f"{case.key} {name}: got {got!r}, expected {case.expected[name]}"
                )

        must = set(taxonomy.map_many(extraction.skills_must).canonical)
        nice = set(taxonomy.map_many(extraction.skills_nice).canonical) - must
        expected_all = case.skills_must | case.skills_nice
        got_all = must | nice
        hits = got_all & expected_all
        report.skills_tp += len(hits)
        report.skills_fp += len(got_all - expected_all)
        report.skills_fn += len(expected_all - got_all)
        report.requirement_correct += sum(1 for s in hits if (s in must) == (s in case.skills_must))
    return report


def responses_path(directory: Path, model: str) -> Path:
    return directory / f"{model.replace(':', '__').replace('/', '_')}.json"


def load_responses(path: Path) -> tuple[str, dict[str, dict[str, Any]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["model"], data["responses"]


def save_responses(
    path: Path, model: str, prompt_version: int, responses: dict[str, dict[str, Any]]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "model": model,
        "prompt_version": prompt_version,
        "responses": dict(sorted(responses.items())),
    }
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def format_report(report: EvalReport) -> str:
    lines = [f"Model: {report.model}  |  cases: {report.cases}  |  invalid: {len(report.invalid)}"]
    lines.append("Field accuracy:")
    for name, score in report.fields.items():
        lines.append(f"  {name:22} {score.correct:3}/{score.total:<3} {score.accuracy:6.1%}")
    lines.append(
        f"Skills: precision {report.precision:.1%}, recall {report.recall:.1%}, "
        f"F1 {report.f1:.1%}; must/nice correct for {report.requirement_accuracy:.1%} "
        f"of the skills found"
    )
    return "\n".join(lines)
