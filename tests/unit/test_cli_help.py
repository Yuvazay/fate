"""CLI help must render on a legacy Windows console (cp1252): regression for a crash on '→'.

Rich falls back to ASCII borders on such consoles, so what must stay encodable is the help text
we supply: command, group and option help strings.
"""

from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from radar.cli import app


def walk(cmd: Any, path: tuple[str, ...] = ()):  # typer vendors its own click
    yield path, cmd
    if hasattr(cmd, "commands"):
        for name, sub in cmd.commands.items():
            yield from walk(sub, (*path, name))


ROOT = typer.main.get_command(app)
ALL = list(walk(ROOT))
LEAVES = [(p, c) for p, c in ALL if not hasattr(c, "commands")]


@pytest.mark.parametrize(("path", "cmd"), ALL, ids=[" ".join(p) or "root" for p, _ in ALL])
def test_help_strings_are_cp1252_safe(path: tuple[str, ...], cmd: Any) -> None:
    texts = [cmd.help or "", cmd.short_help or ""]
    texts += [getattr(p, "help", None) or "" for p in cmd.params]
    for t in texts:
        t.encode("cp1252")


@pytest.mark.parametrize(("path", "cmd"), LEAVES, ids=[" ".join(p) for p, _ in LEAVES])
def test_every_command_has_dry_run_and_help_renders(path: tuple[str, ...], cmd: Any) -> None:
    assert "dry_run" in {p.name for p in cmd.params}, path  # CLAUDE.md 13
    result = CliRunner().invoke(app, [*path, "--help"])
    assert result.exit_code == 0, result.output


def test_all_claude_md_commands_exist() -> None:
    names = {" ".join(p) for p, _ in LEAVES}
    assert {
        "db upgrade",
        "ingest filings",
        "parse",
        "extract",
        "validate",
        "eval label-import",
        "eval run",
        "score fit",
        "signals run",
        "score priority",
        "brief generate",
        "draft generate",
        "sync hubspot",
        "report funnel",
    } <= names
