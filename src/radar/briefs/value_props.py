"""Parser for ``docs/facilio_value_props.md`` — the ONLY source of Facilio module names, claims
and case studies (CLAUDE.md rules 6 and 7).

Format::

    approved_by: <name>
    approved_on: 2026-12-07

    ## Module: <Module name>
    - source: https://...            (page on Facilio's public site)
    - needs: energy_management, maintenance_compliance
    - claim: <claim text copied from that page>

    ## Case study: <title>
    - url: https://...               (public, citable)
    - needs: energy_management
    - text: <summary copied from that page>

Until ``approved_by`` and ``approved_on`` are filled in, the file is treated as unapproved and
brief generation refuses to run. Modules without a source URL and case studies without a URL
are ignored (and reported).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

NEEDS = ("energy_management", "maintenance_compliance", "data_collection", "audit_trail")


@dataclass(frozen=True)
class Module:
    name: str
    source: str
    needs: tuple[str, ...]
    claims: tuple[str, ...] = ()


@dataclass(frozen=True)
class CaseStudy:
    title: str
    url: str
    needs: tuple[str, ...]
    text: str


@dataclass
class ValueProps:
    approved: bool
    approved_by: str | None = None
    approved_on: str | None = None
    modules: list[Module] = field(default_factory=list)
    case_studies: list[CaseStudy] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def module_names(self) -> list[str]:
        return [m.name for m in self.modules]

    def modules_for(self, needs: set[str]) -> list[Module]:
        return [m for m in self.modules if needs.intersection(m.needs)]

    def case_study_for(self, needs: set[str]) -> CaseStudy | None:
        return next((c for c in self.case_studies if needs.intersection(c.needs)), None)


_HEADER_RE = re.compile(r"^##\s+(Module|Case study):\s*(.+?)\s*$", re.IGNORECASE)
_ITEM_RE = re.compile(r"^\s*-\s*(source|url|needs|claim|text):\s*(.*?)\s*$", re.IGNORECASE)
_META_RE = re.compile(r"^(approved_by|approved_on):\s*(.*?)\s*$", re.IGNORECASE)
_URL_RE = re.compile(r"^https?://\S+$")


def parse_value_props(text: str) -> ValueProps:
    vp = ValueProps(approved=False)
    blocks: list[tuple[str, str, dict[str, list[str]]]] = []
    in_comment = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if "<!--" in line:
            in_comment = "-->" not in line
            continue
        if in_comment:
            in_comment = "-->" not in line
            continue
        meta = _META_RE.match(line)
        if meta and not blocks:
            value = meta.group(2).strip() or None
            if meta.group(1).lower() == "approved_by":
                vp.approved_by = value
            else:
                vp.approved_on = value
            continue
        header = _HEADER_RE.match(line)
        if header:
            blocks.append((header.group(1).lower(), header.group(2), {}))
            continue
        item = _ITEM_RE.match(line)
        if item and blocks:
            blocks[-1][2].setdefault(item.group(1).lower(), []).append(item.group(2))

    for kind, name, items in blocks:
        needs = tuple(n.strip() for v in items.get("needs", []) for n in v.split(",") if n.strip())
        bad_needs = [n for n in needs if n not in NEEDS]
        if bad_needs:
            vp.problems.append(f"{name}: unknown needs {bad_needs}")
        needs = tuple(n for n in needs if n in NEEDS)
        if kind == "module":
            source = (items.get("source") or [""])[0]
            if not _URL_RE.match(source):
                vp.problems.append(f"module {name!r} ignored: no source URL")
                continue
            vp.modules.append(Module(name, source, needs, tuple(items.get("claim", []))))
        else:
            url = (items.get("url") or [""])[0]
            if not _URL_RE.match(url):
                vp.problems.append(f"case study {name!r} ignored: no public URL")
                continue
            vp.case_studies.append(CaseStudy(name, url, needs, (items.get("text") or [""])[0]))
    vp.approved = bool(vp.approved_by and vp.approved_on)
    return vp


def load_value_props(path: Path) -> ValueProps:
    if not path.exists():
        return ValueProps(approved=False, problems=[f"{path} not found"])
    return parse_value_props(path.read_text(encoding="utf-8"))
