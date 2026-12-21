# 0008. Organiser: one Claude call per note, deterministic graph writes

Date: 2026-12-21 · Status: accepted

## Decision
After a note is filed, an `organise_note` job sends it to ORGANISER_MODEL (default FAST_MODEL,
Haiku 5.5) with structured output (`organise.vN` prompt). The model returns PARA bucket and
project/area name, entities, facts, entity links, tasks, commitments and episodes. Plain code
(`memory/graph.py`) applies it:

- **Context in**: entities already known that the note names (including people named by first
  name only), with their current facts, and the project/area names in use, so the model reuses
  canonical names and predicates.
- **Entity resolution**: name or alias, case- and punctuation-insensitive; a bare first name
  resolves to the only person with that first name; otherwise a new entity. The user is never an
  entity.
- **Facts**: never deleted. A newer conflicting value supersedes the current one (by
  `valid_from`, then note date); an older one imported later is stored as history. Multi-valued
  predicates (risk, member, decision…) never conflict.
- **Tasks and commitments**: de-duplicated per note, never deleted (the user may have changed
  their status). Direction is decided by who does the work.
- **Derived per note, rebuilt on re-organise**: note-entity edges and episodes.
- **Hand-set PARA** (`para_locked`) is never overwritten.
- Jobs run one at a time on the ingest queue so two notes can't create the same entity at once.

## Why not let the agent write the graph with tools
One structured call is cheaper, testable against fixed expectations, and keeps graph rules
(conflicts, de-duplication, never-delete) in code rather than in a prompt.

## Evidence (fixture vault, organiser eval)
organise.v1 → v3 fixed: first-name duplicates (in code), lost fact history (v2), and two
over-reaches v2 introduced (a rejected option recorded as a fact; a request recorded as a
promise; a promise with the wrong direction). organise.v3: every check 1.00 on two runs.
Answer eval with the graph and orchestrator.v2 tools: 25/26 pass (was 24/26 before Phase 3).

## Known limits
- Duplicate entities that slip through are not merged automatically yet (no merge UI).
- Notes edited in the web app are re-organised; entity facts derived from the old text stay as
  history rather than being retracted.
- The answer-eval judge sees cited note text only, so statements based on graph state (a
  commitment being open/overdue) can be marked unsupported.
