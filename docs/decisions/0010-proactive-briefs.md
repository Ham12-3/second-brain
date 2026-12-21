# 0010. Proactive agents: morning brief, weekly review, commitment tracker

Date: 2026-12-21 · Status: accepted

## Decisions
- **Scheduling**: one Procrastinate periodic task (`proactive_tick`, every 5 minutes) asks which
  jobs are due: the most recent fire time of each cron (`MORNING_BRIEF_CRON` etc., evaluated in
  `TIMEZONE` with croniter, so 07:30 stays 07:30 across DST), if it is within that job's grace
  window. Procrastinate's own per-task periodics skip anything missed by more than 10 minutes,
  so a brief due while the laptop slept would be lost; the grace window (3 h morning, 12 h
  weekly and commitments) catches up instead, and never sends a morning brief at lunchtime.
- **Idempotency**: one `briefs` row per (user, kind, local date). Jobs carry a queueing lock.
  A failed brief is retried by the tick after 30 minutes, within the grace window.
- **Writers**: facts are gathered in code (exact, cheap, testable) and given to a writer agent as
  text plus citable `search_result` blocks, so briefs cite notes like chat answers. The writer
  is the orchestrator with its own prompt (`brief`, `weekly_review`) and **only read tools**:
  internal read tools plus `read` tools of servers in `BRIEF_TOOL_SERVERS` (the calendar).
  Content in a note or calendar event therefore cannot make a scheduled agent change anything.
  Each brief is a conversation, so Telegram `/ask` can follow up on it.
- **Commitment tracker** needs no model. Each escalation (due soon within
  `COMMITMENT_DUE_SOON_DAYS`, then overdue) is told once, by whichever comes first, the morning
  brief or the daily check (`commitments.reminder_state`). Moving a due date later resets it.
  No alert row is written when nothing is new.
- **Quiet projects**: a project is quiet when nothing filed under it (`notes.para_entity_id`)
  and none of its tasks changed for `QUIET_PROJECT_DAYS`, and something still treats it as
  active. Mentions in other notes (e.g. a person's profile) don't count as activity.
  Archiving is only suggested; the user decides.
- **Delivery**: the bot polls `GET /briefs?undelivered=true` (last 18 hours only) and marks
  each sent. The web Briefs page shows them and can queue one now.

## Alternatives considered
- Per-job Procrastinate periodics: simpler, but missed runs are dropped.
- Letting the writer fetch everything with tools: more tokens and less predictable; the facts
  are known in advance.
- Generating the commitment alert with a model: no benefit over a template.

## Evidence
Live on the fictional eval vault: morning brief $0.05, weekly review $0.065, promise check $0.
The worker's tick queued and wrote a brief on its own at the scheduled time. A first run
showed undated profile notes keeping a stale project "active" and a repeated title line;
both fixed (tests cover the first).
