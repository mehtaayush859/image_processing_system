# ADR-0003: Postgres + pgvector for metadata, vectors, full-text search and jobs

Status: Proposed (Gate 5) · Date: 2026-12-05

## Context
We need metadata, vector similarity with *mandatory owner filtering*, keyword search on OCR text, a job queue and an audit log, on a free tier.

## Decision
Postgres 17 with pgvector 0.8.x. Search uses SQL `WHERE owner_id` plus HNSW, combined with `tsvector` full-text search and reciprocal rank fusion. Jobs run on Procrastinate in the same database. Everything sits behind `VectorStore` and `JobQueue` ports with in-memory fakes.

## Alternatives considered
Qdrant: best filtering, embedded mode, a second datastore to secure. Chroma and LanceDB: easy, less operational learning. FAISS: a library, no filtering or persistence story. sqlite-vec: pre-1.0. Redis-based queues (RQ, arq) and Celery: an extra service.

## Consequences
Fewer moving parts, real SQL learning, and tenant isolation in one place. Filtered ANN can underfill results, which pgvector ≥ 0.8 iterative scans address and our tests will cover. Free hosting is Neon (1 GB storage, scales to zero) or self-hosted.
