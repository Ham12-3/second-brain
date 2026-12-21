"""When each proactive job is due.

A worker tick (every few minutes) asks `due_runs`: for each job, the most recent scheduled time
in the user's time zone, if it is within the job's grace window. Generation is idempotent on
(kind, period), so ticks can repeat freely, and a run missed while the worker was down still
happens when it comes back within the grace window (Procrastinate's own periodic tasks would
skip anything older than 10 minutes).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from croniter import croniter

from brainos.config import Settings
from brainos.db.enums import BriefKind


@dataclass(frozen=True)
class Job:
    kind: BriefKind
    cron: str
    grace: timedelta


@dataclass(frozen=True)
class DueRun:
    kind: BriefKind
    scheduled_for: datetime  # aware, in the user's time zone
    period: str  # the local date the run is for: the idempotency key


def jobs(settings: Settings) -> list[Job]:
    return [
        Job(
            BriefKind.MORNING_BRIEF,
            settings.morning_brief_cron,
            timedelta(hours=settings.morning_brief_grace_hours),
        ),
        Job(
            BriefKind.WEEKLY_REVIEW,
            settings.weekly_review_cron,
            timedelta(hours=settings.weekly_review_grace_hours),
        ),
        Job(
            BriefKind.COMMITMENT_ALERT,
            settings.commitment_check_cron,
            timedelta(hours=settings.commitment_check_grace_hours),
        ),
    ]


def last_fire(cron: str, now: datetime, tz: str) -> datetime:
    """The most recent time `cron` fired at or before `now`, as wall-clock time in `tz`."""
    local_now = now.astimezone(ZoneInfo(tz))
    # croniter evaluates in the time zone of its start time (so 07:30 stays 07:30 across DST).
    # Step one second past `now` so a run exactly on the minute counts as fired.
    fired: datetime = croniter(cron, local_now + timedelta(seconds=1)).get_prev(datetime)
    return fired


def period_for(scheduled_for: datetime) -> str:
    return scheduled_for.date().isoformat()


def due_runs(settings: Settings, now: datetime) -> list[DueRun]:
    runs = []
    for job in jobs(settings):
        fired = last_fire(job.cron, now, settings.timezone)
        if now - fired <= job.grace:
            runs.append(DueRun(job.kind, fired, period_for(fired)))
    return runs


def manual_run(kind: BriefKind, now: datetime, tz: str) -> DueRun:
    """A run asked for by hand ("generate now"): it is for today."""
    local = now.astimezone(ZoneInfo(tz))
    return DueRun(kind, local, period_for(local))
