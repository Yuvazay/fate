"""Generate → validate → regenerate (CLAUDE.md 11.2).

Pipeline per artefact: generate → schema check (Pydantic, in the LLM client) → word count →
module allow-list → number matching → placeholders/emails/hype. On failure the errors are fed
back and the text is regenerated, up to ``MAX_REGENERATIONS`` times (CLAUDE.md: "up to 2").
If it still fails, the outcome is ``failed`` with every error, so the caller can store it as
``validation_status='failed'`` and surface it; it is never silently saved as reviewable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from radar.briefs.context import BriefContext
from radar.briefs.validation import validate_brief_text, validate_draft
from radar.llm.client import LLMClient

T = TypeVar("T")

MAX_REGENERATIONS = 2
BRIEF_PROMPT_VERSION = "v1"
DRAFT_PROMPT_VERSION = "v1"


class BriefProse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    opening_line: str = Field(min_length=10, max_length=400)
    discovery_questions: list[str] = Field(min_length=3, max_length=4)


class DraftEmail(BaseModel):
    model_config = ConfigDict(extra="ignore")

    subject: str = Field(min_length=3, max_length=120)
    body: str = Field(min_length=20, max_length=1500)


@dataclass
class Outcome(Generic[T]):
    result: T | None
    passed: bool
    errors: list[str] = field(default_factory=list)
    attempts: int = 0


def load_template(prompts_dir: Path, kind: str, version: str) -> str:
    path = prompts_dir / f"{kind}_{version}.md"
    if not path.exists():
        raise FileNotFoundError(f"prompt file not found: {path}")
    return path.read_text(encoding="utf-8")


def _render(template: str, ctx: BriefContext, extra: dict[str, str] | None = None) -> str:
    out = (
        template.replace("{{COMPANY}}", ctx.company_name)
        .replace("{{FISCAL_YEAR}}", ctx.fiscal_year)
        .replace("{{FACTS}}", ctx.facts_for_prompt())
        .replace("{{MODULES}}", ctx.modules_for_prompt())
    )
    for k, v in (extra or {}).items():
        out = out.replace("{{" + k + "}}", v)
    return out


def _feedback(errors: list[str]) -> str:
    return (
        "\n\nYour previous answer failed validation:\n- "
        + "\n- ".join(errors)
        + "\nFix every problem. Use only numbers that appear in the facts above."
    )


def generate_brief_prose(llm: LLMClient, ctx: BriefContext, template: str) -> Outcome[BriefProse]:
    approved = [m.name for m in ctx.modules]
    base = _render(template, ctx)
    errors: list[str] = []
    for attempt in range(MAX_REGENERATIONS + 1):
        prompt = base + (_feedback(errors) if errors else "")
        prose = llm.generate_json(
            prompt, BriefProse, temperature=0.0, cache_key=f"brief|{attempt}|{prompt}"
        )
        report = validate_brief_text(
            prose.opening_line, prose.discovery_questions, [], approved, ctx.allowed
        )
        if report.ok:
            return Outcome(prose, True, [], attempt + 1)
        errors = report.errors
    return Outcome(prose, False, errors, MAX_REGENERATIONS + 1)


def generate_draft(
    llm: LLMClient, ctx: BriefContext, prose: BriefProse, template: str
) -> Outcome[DraftEmail]:
    approved = [m.name for m in ctx.modules]
    base = _render(template, ctx, {"OPENING_LINE": prose.opening_line})
    errors: list[str] = []
    for attempt in range(MAX_REGENERATIONS + 1):
        prompt = base + (_feedback(errors) if errors else "")
        draft = llm.generate_json(
            prompt, DraftEmail, temperature=0.0, cache_key=f"draft|{attempt}|{prompt}"
        )
        report = validate_draft(draft.subject, draft.body, approved, ctx.allowed)
        if report.ok:
            return Outcome(draft, True, [], attempt + 1)
        errors = report.errors
    return Outcome(draft, False, errors, MAX_REGENERATIONS + 1)


def render_brief_markdown(ctx: BriefContext, prose: BriefProse | None) -> str:
    """Human-readable brief in the CLAUDE.md 11.1 section order (case study only if real)."""
    lines = [f"# {ctx.company_name} — sales brief ({ctx.fiscal_year})", "", "## Snapshot"]
    lines += [f"- {f.cite()}" for f in ctx.snapshot]
    if ctx.filing_url:
        lines.append(f"- Source filing: {ctx.filing_url}")
    lines += ["", "## Likely pain points"]
    lines += [f"- {p.text}" for p in ctx.pain_points] or ["- None identified from the filing."]
    lines += ["", "## Fitting Facilio modules"]
    lines += [f"- {m.name} ({m.source})" for m in ctx.modules] or [
        "- None: no approved module matches these needs (see docs/facilio_value_props.md)."
    ]
    if ctx.signal is not None:
        lines += [
            "",
            "## Live signal",
            f"- {ctx.signal.signal_type}: {ctx.signal.title} ({ctx.signal.url or 'no URL'})",
        ]
    if prose is not None:
        lines += ["", "## Opening line", prose.opening_line, "", "## Discovery questions"]
        lines += [f"{i}. {q}" for i, q in enumerate(prose.discovery_questions, 1)]
    if ctx.case_study is not None:
        lines += [
            "",
            "## Relevant case study",
            "- "
            + (
                f"{ctx.case_study.title} ({ctx.case_study.url})"
                if ctx.case_study.text.strip() in ("", ctx.case_study.title.strip())
                else f"{ctx.case_study.title}: {ctx.case_study.text} ({ctx.case_study.url})"
            ),
        ]
    return "\n".join(lines)
