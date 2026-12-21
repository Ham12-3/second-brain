# 0004. Embeddings behind an interface, fixed-size column

Date: 2026-12-21 · Status: interface accepted; OpenAI provider superseded by ADR 0006

## Decision
An `Embedder` interface with an OpenAI implementation (`text-embedding-3-small`, 1536 dims) and a
deterministic fake for tests. The column is `vector(1536)` with an HNSW cosine index. Each chunk
stores `embedding_model`.

## Consequences
- Switching to a model with the same size: config change plus a re-embed job.
- A different size: a migration plus a re-embed job. The app refuses to start if
  `EMBEDDING_DIMENSIONS` and the column disagree, so they can't silently mismatch.
- CI and unit tests need no embedding API key.
