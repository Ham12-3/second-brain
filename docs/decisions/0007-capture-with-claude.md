# 0007. Capture: Claude web fetch for links, Claude for PDFs, no voice yet

Date: 2026-12-21 · Status: accepted

## Context
Phase 2 captures text, links, files and voice from Telegram and the web, under the
Anthropic-only rule (ADR 0006). Claude's API has no audio input.

## Decisions
- **Links**: FAST_MODEL with Anthropic's server-side web fetch tool
  (`web_fetch_20260318`, `max_uses: 1`, `allowed_callers: ["direct"]` so the raw text comes
  back without code-based filtering). The fetched text is stored as the note; Claude does not
  rewrite it. BrainOS never requests arbitrary URLs itself, so there is no SSRF surface.
  Pages that need JavaScript, or that block automated fetchers, fail with a clear error.
- **PDFs** (uploaded or linked): sent to FAST_MODEL as a document block and transcribed to
  markdown. Handles scans and tables. Capped at `PDF_MAX_PAGES` (100) and `MAX_UPLOAD_MB` (20).
- **Voice notes**: not supported yet; the bot says so. Options later: local Whisper, or store
  audio untranscribed.
- **Uploads** are raw request bodies (`?filename=`), so no multipart dependency. PDFs go to
  content-addressed blob storage (`BLOB_DIR`, local now, object storage in production).
- **Telegram bot**: separate package, long polling (no public URL), calls the API with
  `SERVICE_TOKEN`; serves only `TELEGRAM_ALLOWED_CHAT_ID`.
- **Retries**: only transient failures (network, rate limit, 5xx, DB connection) are retried
  by the queue; bad input fails once and can be retried from the Inbox.

## Consequences
- A link costs one Haiku call plus the page's tokens (~2.5k for an average page, capped by
  `URL_MAX_CONTENT_TOKENS`). Anthropic's fetch cache may return a slightly old copy.
- Fetched pages and PDFs are untrusted. The extraction calls give the model no tools that act
  outside BrainOS, and the content is stored as note data like everything else.
