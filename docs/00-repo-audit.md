# 00 — Repository Audit (Phase 0)

Date: 2026-12-05 · Commit audited: `02d43d4` (main) · Auditor: Claude Code
Method: read every file; ran server + client locally in an isolated venv (outside the repo) with the
1000×1000 sample and synthetic images ≤ 50×50 px (plus deliberate small "amplification" inputs).
Evidence scripts were kept outside the repo (scratchpad) and are not part of the project.

## 1. Inventory (verified)

| File | Lines/size | Notes |
|---|---|---|
| `server.py` | ~110 lines | gRPC server, Pillow processing |
| `client.py` | ~175 lines | Interactive CLI client |
| `image_processor.proto` | 1 service, 2 messages | Unary RPC `ProcessImage` |
| `image_processor_pb2.py`, `_pb2_grpc.py` | generated | Committed; protobuf gencode 5.29.0, grpcio gencode 1.70.0 |
| `Sample_image1.jpg` | 195 KB, 1000×1000 RGB JPEG | Committed binary |
| `README.md` | 12 run steps | Windows-oriented |

Missing: `requirements.txt`/`pyproject.toml`, `.gitignore`, LICENSE, tests, CI, Dockerfile, type hints,
lint config. 9 commits (2025-03-06 → 2025-03-09), several "Deleting X" commits = file swaps, not history.
The prompt's description of the repo is **accurate**.

## 2. Architecture and data flow

```mermaid
sequenceDiagram
  participant U as User (terminal)
  participant C as client.py
  participant S as server.py (gRPC :50051, 10 threads)
  U->>C: image path + menu choices
  C->>C: read file bytes (no validation), write original_image.png to CWD
  C->>S: ProcessImage(image_data, operations[], rotate_degrees, resize_w/h, thumbnail...)
  S->>S: Image.open(bytes) → apply ops in order → PNG-encode each step
  S-->>C: processed PNG + thumbnail PNG + every intermediate PNG + message
  C->>C: write final_processed_image.png / final_thumbnail.png, open in viewer
```

Single unary RPC, all state in one request, plaintext channel, no persistence. Server logs = `print()`.

## 3. Features (what actually works)

| Feature | Status | Evidence |
|---|---|---|
| Flip horizontal / vertical | Works | probe |
| Grayscale | Works | output mode `L` |
| Resize (w,h > 0) | Works; non-positive values silently ignored | `negative resize` → original size, "Success" |
| Rotate N° | Works but see bugs B1, B2 | probe |
| Thumbnail | Works (`Image.thumbnail`, keeps aspect) | sample run |
| Chained ops in one call | Works | 5 ops on sample, 0.16 s |
| Intermediate images | Returned but **never used by client** | `inter=5` in response, unused in `client.py` |
| CLI client on macOS | **Broken** (B3) | see §5 |

## 4. Dependencies and vulnerabilities

No dependency file exists, so versions are implied by the generated stubs.

| Package | Implied by stubs | Latest installed today | pip-audit (2026-12-05, PyPI/OSV DB) |
|---|---|---|---|
| protobuf | ≥ 5.29.0 | 7.36.2 | **5.29.0: 2 advisories** — PYSEC-2026-1805 (fixed 5.29.6), PYSEC-2026-1806 (fixed 5.29.5). Latest: none |
| grpcio | ≥ 1.70.0 | 1.86.0 | 1.70.0: none · latest: none |
| pillow | unpinned | 13.0.0 | latest: none |

Advisory details not yet read — **unverified** beyond IDs/fix versions from pip-audit output. Fix:
pin and lock everything (M0). Stubs generated with 5.29 still import under protobuf 7.36.2 (verified),
but should be regenerated at build time rather than committed.

## 5. Bugs and code quality

| # | Finding | Severity | Evidence |
|---|---|---|---|
| B1 | **Rotate direction inverted.** Menu "Rotate Right (90°)" sends `+90`; Pillow rotates counter-clockwise for positive angles → image turns **left**. | Medium (functional) | marker pixel test: `+90` moved top-left → bottom-left |
| B2 | **Single `rotate_degrees` field for many rotate ops.** Every rotate in the list uses the *last* value entered (90 then −90 → both −90). Same for resize. | Medium | `two rotates` probe |
| B3 | **Client unusable on macOS/Linux**: `os.startfile` is Windows-only. Its `AttributeError` is caught by `except Exception` in `load_image`, which reports "enter a valid image path" and loops forever. | High (functional) | ran client: loop reproduced |
| B4 | CMYK JPEG (common from print workflows) fails: `cannot write mode CMYK as PNG`. | Medium | probe |
| B5 | Unknown operations silently ignored but still produce an intermediate image and "Success". | Low | `unknown op` probe |
| B6 | Thumbnail defaults disagree: client init 30×30, prompt says "default (300x300)", server falls back to 30×30. | Low | code |
| B7 | `int(input(...))` for rotate/resize unguarded → `ValueError` crashes client. | Low | code |
| B8 | EXIF orientation ignored (no `ImageOps.exif_transpose`) → phone photos can come out sideways. | Low | code |
| Q1 | Intermediate PNGs encoded and shipped for every op, unused → wasted CPU and bandwidth (see S4). | — | 2.4 MB response for a 195 KB input |
| Q2 | Broad `except Exception` in server and client hides bugs; errors returned as `message` string with gRPC status OK instead of proper status codes. | — | code |
| Q3 | Generated code and a binary sample committed; no `.gitignore`; client writes outputs into CWD. | — | repo |
| Q4 | `serve()` is a static method on the servicer (mixes transport and lifecycle); no graceful shutdown, no config (port hard-coded). | — | code |
| Q5 | No type hints, tests, lint, logging framework. Dead code: unused `intermediate_images` path. | — | repo |

Good: the processing logic is small and readable; ops applied in order; single round trip;
`ImageProcessor` class is a reasonable seam to extract into a pure, testable core.

## 6. Security review of current code (treated as an attack target)

| # | Issue | Severity (local CLI / if exposed) | Evidence & notes |
|---|---|---|---|
| S1 | **Output-amplification DoS via resize.** Pillow's decompression-bomb check only runs on *decode*; `resize` has no bound. A ~100-byte 1×1 PNG + `resize 30000×30000` makes the server allocate a ~2.7 GB RGB buffer and work ~6 s. With 10 worker threads, a few parallel requests can OOM the host. | Low / **Critical** | `resize 20000x20000` → 400 MP output, "Success"; 30000² ran 6 s; server RSS 569 MB after runs |
| S2 | **Rotate with `expand=True`** grows canvas (up to ~2× area at 45°) — second amplification path. Decode bomb check did stop a 400 MP *input*. | Low / High | `rotate 20000x20000` rejected at decode only |
| S3 | **Operation-count amplification.** `operations` list unbounded; each op copies the image and PNG-encodes it. 100 ops on the sample → 26.9 MB response (blocked only by the *client's* default 4 MB limit — after the server did all the work). | Low / High | `100 ops` probe |
| S4 | **No authentication / authorization**; binds `[::]:50051` (all interfaces, IPv4+IPv6), not localhost. Anyone on the network can use it. | Medium / Critical | `server.py` |
| S5 | **Plaintext channel** (`add_insecure_port`, `insecure_channel`): images readable/modifiable in transit. | Low / High | code |
| S6 | **Trusts all Pillow formats** — `Image.open` with no `formats=` accepts all 43 registered decoders (GIF, BMP, PSD, TIFF, EPS, FITS, …) despite "jpg/jpeg/png only". Larger parser attack surface; EPS delegates to Ghostscript if installed (not installed on this Mac, verified). | Medium / High | GIF and BMP accepted in probe |
| S7 | **No deadlines, rate limits, or concurrency cap** beyond thread pool; no request timeout server-side. | Low / High | code |
| S8 | **Error message leakage**: raw exception text returned to client (internal object reprs, library messages). | Low / Medium | `cannot identify image file <_io.BytesIO object at 0x...>` |
| S9 | **Log injection**: operation strings printed verbatim (`Applying operation: rm -rf /`). No structured logging, no request IDs, no audit trail. Newlines/ANSI escapes in op names can forge log lines. | Low / Medium | server log |
| S10 | Client: arbitrary local path read (fine for a local CLI, by design) and fixed output filenames silently overwrite files in CWD. | Low | code |
| S11 | Supply chain: no pinned or locked deps, no scanning; implied protobuf 5.29.0 has 2 advisories. | Medium | §4 |

Mitigations already present (by defaults, not design): gRPC default 4 MB max *receive* message
(server rejected a 5 MB request — verified); Pillow `MAX_IMAGE_PIXELS` error at 178,956,970 px on decode (verified).
Neither limits CPU, memory from transforms, or response size the server builds. Privacy positive: output
is re-encoded PNG, so input EXIF (incl. GPS) is not carried through.

## 7. Tests and coverage

None. 0% coverage. No CI. The probe in this audit is the first executable evidence of behaviour.

## 8. Honest assessment

**Good:** clear minimal gRPC design, ordered op pipeline, single round trip, and readable code — a fine
learning project and a credible seed.
**Weak:** it is a 2-file demo, not a service: no packaging, tests, or config; client broken off Windows;
two functional bugs in rotate; and trivially DoS-able if exposed. As-is it adds little resume value.
The value is in what we turn it into: the core (`ImageProcessor`) becomes a **pure, bounded, tested
image-ops library** that every later feature (API, agent tools, MCP, pipeline) calls through.

## 9. Carry into M0/M1 (preview, not yet approved)
Fix B1–B8; per-op parameters in the proto (fixes B2); allow-list formats; pixel/size/op-count/output
limits; deadlines; TLS + auth; proper gRPC status codes; structured logs; tests reproducing S1–S3 first.
