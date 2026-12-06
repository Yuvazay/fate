"""LLM classification of raw items into the signal taxonomy (CLAUDE.md 10.4).

The classifier only labels; it never touches scores. Output is schema-validated.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from radar.llm.client import LLMClient
from radar.signals.taxonomy import LlmSignalType

CLASSIFY_PROMPT_VERSION = "v1"


class SignalClassification(BaseModel):
    model_config = ConfigDict(extra="ignore")

    signal_type: LlmSignalType
    confidence: float = Field(ge=0.0, le=1.0)
    summary: str = Field(max_length=300)


def load_classify_prompt(prompts_dir: Path, version: str = CLASSIFY_PROMPT_VERSION) -> str:
    path = prompts_dir / f"classify_signal_{version}.md"
    if not path.exists():
        raise FileNotFoundError(f"prompt file not found: {path}")
    return path.read_text(encoding="utf-8")


def classify_item(
    llm: LLMClient,
    template: str,
    *,
    company: str,
    source: str,
    title: str,
    text: str,
    cache_key: str,
) -> SignalClassification:
    prompt = (
        template.replace("{{COMPANY}}", company)
        .replace("{{SOURCE}}", source)
        .replace("{{TITLE}}", title)
        .replace("{{TEXT}}", text[:4000])
    )
    return llm.generate_json(prompt, SignalClassification, cache_key=f"classify|{cache_key}")
