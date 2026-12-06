# Architecture Decision Records

- [ADR-0001](0001-python-toolchain.md): Python 3.14 + uv toolchain
- [ADR-0002](0002-grpc-plus-rest.md): Keep gRPC, add REST, share one core
- [ADR-0003](0003-postgres-pgvector.md): Postgres + pgvector for metadata, vectors, full-text search and jobs
- [ADR-0004](0004-local-onnx-models.md): Local ONNX models for embeddings, OCR and injection classification
- [ADR-0005](0005-agent-and-llm-provider.md): Hand-written agent loop behind an LLM provider port
- [ADR-0006](0006-mcp-server.md): MCP server using the official SDK, as an API client
- [ADR-0007](0007-sandboxed-decoding.md): Decode and transform untrusted images in a sandboxed child process
- [ADR-0008](0008-observability.md): OpenTelemetry + structlog + Prometheus
- [ADR-0009](0009-kubernetes.md): Kubernetes via kind + Kustomize in CI; demo hosting decided later
- [ADR-0010](0010-evaluation-harness.md): Own evaluation harness with deterministic CI mode
- [ADR-0011](0011-no-url-fetch-and-format-allowlist.md): No URL fetching; JPEG/PNG/WebP allowlist
