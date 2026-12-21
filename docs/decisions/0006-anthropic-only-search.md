# 0006. Anthropic-only stack: Claude chunk enrichment instead of embeddings

Date: 2026-12-21 · Status: accepted · Supersedes the provider choice in ADR 0004

## Context
The owner wants only Anthropic as an external AI provider. Anthropic has no embedding model
(its docs point to Voyage AI, a separate company), so OpenAI or Voyage embeddings are out.

## Options
- **Claude-enriched keywords**: at import, FAST_MODEL writes likely search terms and short
  questions per chunk (Anthropic's "contextual retrieval" idea applied to keyword search).
  Only Anthropic's API; no new dependencies.
- **Local open-weight embeddings** (e.g. voyage-4-nano, bge-small): no external API, best
  paraphrase matching, but a heavy dependency (ONNX/PyTorch) and CPU/RAM on the worker host.
- **Both**, fused by the existing RRF step.

## Decision
Claude-enriched keywords. Embeddings stay behind the `Embedder` interface
(`EMBEDDING_PROVIDER=none` by default) and the vector column and HNSW index stay in the
schema, so a local model can be added later without touching search.

## Details
- `enrich.v2` prompt, structured output, one call per note (30 chunks per call).
- Only the terms are indexed (tsvector weight C). Indexing the context sentence too made no
  measurable difference and repeats the passage's own words.
- Enrichment is index-only; the agent sees the note's own text. A failed call indexes the chunk
  without enrichment.

## Evidence (fixture vault, 26 questions incl. 6 hard paraphrases with no word overlap)
| Setup | recall@5 | MRR | hard recall@5 |
|---|---|---|---|
| Plain keywords | 0.75 | 0.60 | 0.00 |
| + enrich.v1 terms (2 runs) | 0.92-0.96 | 0.76-0.81 | 0.67-0.83 |
| + enrich.v2 terms (2 runs) | 0.96 | 0.76 | 0.83 |
| Earlier: fake embeddings, 20 easy questions | 1.00 | 0.76 | - |

Answer eval on enrich.v2 (Opus 5.5 agent, Haiku 5.5 judge): 24/26 pass, required facts 1.00,
citation recall 1.00, $0.56 per run. Run-to-run noise from enrichment is about ±0.03 MRR.

## Consequences
- Import costs a Haiku call per note (fractions of a cent).
- Retrieval quality depends on the enrichment prompt: re-run `make eval` after changing it.
- If paraphrase recall on the real vault is poor, add a local embedding model (option 2).
