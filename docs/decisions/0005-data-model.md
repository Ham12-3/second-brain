# 0005. Data model changes from the starting brief

Date: 2026-12-21 · Status: accepted

## Changes and why
- **`users`** table; every other table has `user_id` (single user now, multi-user possible).
- **`items.content_hash`** unique per user: re-importing the same content is a no-op.
- **`items.status`** gains `processing` so stuck jobs can be detected and retried.
- **`facts`** (new): dated subject–predicate–value claims with `is_current` and
  `superseded_by_id`. "Keep both conflicting facts, mark the newer current" needs facts as rows.
- **`note_revisions`** (new): snapshot before every edit; nothing is lost when notes are edited
  in the web app or via markdown.
- **`note_links`** (new): note-to-note links such as `[[wikilinks]]`, with unresolved targets kept.
- **`notes.source_path`**: stable key for imported files. Survives DB rebuilds, so evals and the
  markdown export use it instead of UUIDs.
- **`chunks`**: `ordinal`, `context` (title + heading trail, weighted higher in search),
  `token_count`, `embedding_model`, generated weighted `tsvector`.
- **`agent_steps`** (new): one row per model/tool call instead of a JSON blob in `agent_runs`.
- **`conversations` / `conversation_messages`** (new): append-only history stored as raw API
  content blocks.
- **`episode_entities`** (new): episodes link to many entities.
- Soft deletes (`deleted_at`) instead of deletes.
- **Enums** as VARCHAR + CHECK rather than native Postgres enums: changing a CHECK is a plain
  migration, while native enum changes are awkward in Alembic.
