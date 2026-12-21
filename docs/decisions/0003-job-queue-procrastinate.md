# 0003. Background jobs on Procrastinate (Postgres), no Redis

Date: 2026-12-21 · Status: accepted

## Context
We need a worker for the write path and cron jobs in Europe/London. The brief suggested Redis
with Celery, Arq or Dramatiq.

## Options
- **Arq**: async-native, but its README says it is in maintenance-only mode.
- **Celery**: mature, but heavy and sync-first; awkward with async SQLAlchemy.
- **Dramatiq + Redis + APScheduler**: solid, but sync-first and adds two moving parts.
- **Procrastinate**: Postgres-backed, async, retries, periodic tasks with `tzinfo`.

## Decision
Procrastinate. Integration (schema install alongside Alembic) lands in Phase 1.

## Consequences
- One fewer service locally and in production (Supabase is already Postgres).
- Jobs and data share a database, so a capture and its processing job can be written together.
- Throughput is lower than Redis, which is irrelevant at single-user volume.
- Cron times in a DST transition hour can skip or repeat; our times (07:30, 08:00, 18:00) avoid them.
