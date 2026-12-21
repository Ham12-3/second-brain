# Hybrid search notes

Combine keyword search (BM25 or Postgres full-text) with vector search, then merge the two ranked lists with reciprocal rank fusion. A constant of k = 60 is the common default. Keyword search wins on exact names and codes; embeddings win on paraphrase.
