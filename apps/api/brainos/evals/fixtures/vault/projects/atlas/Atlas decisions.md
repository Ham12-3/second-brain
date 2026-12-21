---
date: 2026-02-24
---
# Atlas decisions

## 2026-02-10: Storage

We chose Postgres with the pgvector extension over Neo4j. The team already runs Postgres in production, so on-call and backups stay the same, and a separate graph database would add licence and operations cost we can't justify yet. Graph traversals are modelled as edge tables with recursive queries.

## 2026-02-24: Embeddings

Embeddings use OpenAI text-embedding-3-small (1536 dimensions). Revisit if retrieval quality on product names is poor.
