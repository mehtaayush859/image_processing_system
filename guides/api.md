# API reference

[← Back to the README](../README.md)

REST and gRPC share one service, one set of scopes and one set of error codes.

## REST

`POST /v1/transform` (scope `transform`) accepts a `multipart/form-data` body with two fields:

| Field | Type | Description |
|---|---|---|
| `image` | file | JPEG, PNG or WebP |
| `spec` | JSON string | `{"ops": [...], "thumbnail": {"max_width": 256, "max_height": 256}}` |

The supported operation objects are:
- `{"op": "flip", "axis": "horizontal" | "vertical"}`
- `{"op": "rotate", "degrees_cw": <int>}`
- `{"op": "grayscale"}`
- `{"op": "resize", "width": <int>, "height": <int>}`

A successful response looks like this:

```json
{"image": "<base64 PNG>", "thumbnail": "<base64 PNG or null>", "width": 800, "height": 600}
```

Errors use a single format:

```json
{"error": {"code": "limit_exceeded", "message": "output would be 30000x30000; limit is 8192px per side and 25000000 pixels"}}
```

Asset routes exist only in storage mode. Another owner's asset is indistinguishable from a missing one (404).

| Route | Scope | Result |
|---|---|---|
| `POST /v1/assets` (multipart `image`) | `assets:write` | 202 `received` (processed by the worker); 200 with the existing asset if these bytes were already uploaded |
| `GET /v1/assets?limit=&cursor=` | `assets:read` | Newest first; `next_cursor` for the next page |
| `GET /v1/assets/{id}` | `assets:read` | Asset metadata |
| `GET /v1/assets/{id}/content` | `assets:read` | The metadata-free PNG, as an attachment with `nosniff`; 409 unless `ready` |
| `GET /v1/assets/{id}/scan` | `assets:read` | Injection scan report: risk score, verdict, findings (excerpts are untrusted text); 409 until scanned |
| `POST /v1/assets/{id}/review` | `assets:write` | Ask the operator to review a quarantine; one open request per asset (repeats return it), 409 unless `quarantined`. The scan report's `review_requested_at` shows it until the rescan |
| `DELETE /v1/assets/{id}` | `assets:write` | 204 |
| `POST /v1/search` (JSON) | `search` | `query` (1-200 chars) or `similar_to` (asset ID); `limit` 1-50, `created_after`/`created_before` (with timezone), `max_risk`. Ready assets, best first, with RRF `score`, `vector_rank`, `keyword_rank` and the `rankers` that ran; 409 if `similar_to` has no embedding |
| `POST /v1/ask` (JSON) | `ask` | `question` (1-500 chars). Returns `answer` (plain text), `grounded`, `citations` (asset IDs the answer cites), `sources` (images given to the model) and `rankers`; 503 `unavailable` without a model, `busy` at the concurrency cap |

Web agent routes (storage mode with web accounts) take a **browser session only**: cookie, `X-CSRF-Token` and our
`Origin` on POST. Any request with an `Authorization` header gets 403. Another user's run is 404.

| Route | Result |
|---|---|
| `GET /v1/agent/runs` | `enabled` (a model is configured) and your runs still in memory, newest first |
| `POST /v1/agent/runs` (`{"task"}`, 1-2000 chars) | 202 with the run (`running`); 409 `conflict` while you have an active run, 429 over the start rate, 503 `busy` at capacity or `unavailable` without a model |
| `GET /v1/agent/runs/{id}` | Status, `steps` (tool, outcome, asset), `pending` (`call_id`, tool, validated `arguments`, `expires_at`) while `awaiting_approval`, `answer` and `citations` when `done`, `outputs`; after 15 minutes only the status |
| `POST /v1/agent/runs/{id}/approve` or `/deny` (`{"call_id"}`) | 202; 409 `conflict` unless `call_id` is the one pending (used, replaced or expired) |
| `GET /v1/agent/runs/{id}/outputs/{n}` | An image the run made: PNG attachment with `nosniff` and a sandbox CSP |

## gRPC

The contract is defined in `proto/sightguard/v1/image_service.proto`:

```proto
service ImageService {
  rpc Transform(TransformRequest) returns (TransformResponse);
}
```

Each `Op` is a `oneof` of `Flip`, `Rotate`, `Grayscale` or `Resize`, so every operation carries its own parameters.
Authentication uses the `authorization: Bearer <key>` metadata entry. On failure, the server sets a standard status code
and a `sightguard-error-code` trailing-metadata entry that contains the same code as the REST API. The
`grpc.health.v1.Health` service is available without authentication.

## Error codes

| Code | HTTP | gRPC | Cause |
|---|---|---|---|
| `invalid_request` | 400 | `INVALID_ARGUMENT` | Malformed or unknown fields, unknown operation, out-of-range parameter |
| `unauthenticated` | 401 | `UNAUTHENTICATED` | Missing, malformed, unknown or expired key |
| `permission_denied` | 403 | `PERMISSION_DENIED` | Key lacks the required scope |
| `payload_too_large` | 413 | `RESOURCE_EXHAUSTED` | Upload or decoded pixel count over the limit |
| `unsupported_format` | 415 | `INVALID_ARGUMENT` | Not JPEG, PNG or WebP |
| `corrupt_image` | 422 | `INVALID_ARGUMENT` | File cannot be decoded |
| `limit_exceeded` | 422 | `INVALID_ARGUMENT` | Operation chain exceeds size or count limits |
| `resource_exhausted` | 422 | `RESOURCE_EXHAUSTED` | Processing exceeded its CPU, memory or time budget |
| `not_found` | 404 | `NOT_FOUND` | No such asset for this owner |
| `quota_exceeded` | 409 | `RESOURCE_EXHAUSTED` | Owner reached `max_assets_per_owner` |
| `not_ready` | 409 | `FAILED_PRECONDITION` | Asset still processing, or rejected |
| `conflict` | 409 | `ABORTED` | Agent: a run is already active, or the approval's `call_id` is not the pending one |
| `rate_limited` | 429 | `RESOURCE_EXHAUSTED` | Rate limit hit; `Retry-After` header / `retry-after` trailer |
| `busy` | 503 | `UNAVAILABLE` | All sandbox slots in use; retry later |
| `unavailable` | 503 | `UNAVAILABLE` | Database, blob storage or language model unreachable (or no model configured) |
| `internal` | 500 | `INTERNAL` | Unexpected server error |
