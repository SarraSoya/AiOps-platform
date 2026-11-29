# ADR-006: Hybrid retrieval and grounded-answer contract

- Status: Accepted
- Date: 2026-11-27

## Context

Dense retrieval can miss exact identifiers, while lexical retrieval can miss
semantic matches. Fluent answers without verifiable evidence are not successful
RAG outcomes.

## Decision

Combine pgvector and PostgreSQL full-text candidates using versioned reciprocal
rank fusion. Require structured source and chunk citations, reject citations not
present in the supplied context, and require abstention when evidence is
insufficient. Do not add a neural reranker to the initial baseline.

## Consequences

- Retrieval quality improves without another database.
- Retrieval and grounding configurations must be versioned and benchmarked.
- Structural citation validation does not replace semantic faithfulness tests.
- Quality degradation can be injected through controlled, auditable parameters.
