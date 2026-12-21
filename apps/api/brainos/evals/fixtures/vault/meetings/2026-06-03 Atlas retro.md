---
date: 2026-06-03
---
# Atlas retrospective

## Went well

pgvector performed better than expected: p95 search latency is 40 ms on the full data set.

## Didn't go well

The nightly CRM export failed four times in May and nobody noticed for a day.

## Actions

- Ben to add data-quality checks and alerting on the export by 20 June.
- Me to write the on-call runbook.
