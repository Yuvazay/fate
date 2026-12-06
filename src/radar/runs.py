"""``workflow_runs`` logging: every CLI command records start, end, status and summary."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from radar.db.models import WorkflowRun


@dataclass
class RunHandle:
    id: int | None
    summary: dict[str, Any] = field(default_factory=dict)
    status: str = "success"


@contextmanager
def track_run(
    sf: sessionmaker[Session], command: str, *, dry_run: bool, params: dict[str, Any] | None = None
) -> Iterator[RunHandle]:
    """Record a run in its own short transactions, so it is visible even if the work fails.

    The body sets ``handle.summary`` (and may set ``handle.status`` to 'stopped' for a clean
    quota stop). Any exception marks the run 'failed' and is re-raised.
    """
    with sf() as s:
        row = WorkflowRun(command=command, status="running", dry_run=dry_run, params=params or {})
        s.add(row)
        s.commit()
        run_id = row.id
    handle = RunHandle(id=run_id)
    error: str | None = None
    try:
        yield handle
    except BaseException as exc:
        handle.status = "failed"
        error = f"{type(exc).__name__}: {exc}"[:2000]
        raise
    finally:
        with sf() as s:
            row2 = s.get(WorkflowRun, run_id)
            if row2 is not None:
                row2.status = handle.status
                row2.summary = _jsonable(handle.summary)
                row2.error = error
                row2.finished_at = datetime.now(UTC)
                s.commit()


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [_jsonable(v) for v in value]
    if isinstance(value, str | int | float | bool) or value is None:
        return value
    return str(value)
