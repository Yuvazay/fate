"""ESG page change detection (CLAUDE.md 10.2). Pure text functions; fetching is in runner.

Only meaningful *added* text produces a signal. Lines that differ only by dates, copyright
years, "last updated" stamps or numbers-only cells are treated as noise.
"""

from __future__ import annotations

import difflib
import hashlib
import re

from bs4 import BeautifulSoup

NOISE_TAGS = ("script", "style", "noscript", "nav", "footer", "header", "form", "svg", "iframe")
_MONTHS = (
    r"jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?|"
    r"sep(t(ember)?)?|oct(ober)?|nov(ember)?|dec(ember)?"
)
_DATE_RE = re.compile(
    r"\b(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2}|"
    rf"\d{{1,2}}(st|nd|rd|th)?\s+({_MONTHS})\.?,?\s+\d{{4}}|({_MONTHS})\.?\s+\d{{1,2}},?\s+\d{{4}})\b",
    re.IGNORECASE,
)
_NOISE_LINE_RE = re.compile(
    r"^(©|copyright|all rights reserved|last (updated|modified)|updated on|cookie|"
    r"accept( all)? cookies|skip to (main )?content)",
    re.IGNORECASE,
)
MIN_MEANINGFUL_CHARS = 20


def extract_main_text(html: str) -> str:
    """Visible main text: <main>/<article> if present, minus scripts/nav/footer; one line per
    block, whitespace collapsed, empty lines dropped."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(list(NOISE_TAGS)):
        tag.decompose()
    root = soup.find("main") or soup.find("article") or soup.body or soup
    lines = []
    for raw in root.get_text("\n").splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def added_lines(old: str, new: str) -> list[str]:
    """Lines present in ``new`` but not ``old`` (by unified diff)."""
    diff = difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
    return [ln[1:] for ln in diff if ln.startswith("+") and not ln.startswith("+++")]


def _strip_dates(line: str) -> str:
    return _DATE_RE.sub("", line)


def is_noise(line: str, removed: set[str]) -> bool:
    """A line is noise if it is boilerplate, too short once dates are removed, or equals a
    removed line after removing dates (i.e. only a date changed)."""
    stripped = line.strip()
    if _NOISE_LINE_RE.match(stripped):
        return True
    without_dates = re.sub(r"\s+", " ", _strip_dates(stripped)).strip()
    if len(re.sub(r"[\d\W_]+", "", without_dates)) < MIN_MEANINGFUL_CHARS:
        return True
    return without_dates in removed


def meaningful_additions(old: str, new: str) -> list[str]:
    """Added lines that are not layout/date noise."""
    diff = list(difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0))
    removed = {
        re.sub(r"\s+", " ", _strip_dates(ln[1:])).strip()
        for ln in diff
        if ln.startswith("-") and not ln.startswith("---")
    }
    adds = [ln[1:] for ln in diff if ln.startswith("+") and not ln.startswith("+++")]
    return [ln for ln in adds if not is_noise(ln, removed)]
