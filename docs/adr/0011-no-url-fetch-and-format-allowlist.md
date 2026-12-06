# ADR-0011: No URL fetching; JPEG/PNG/WebP allowlist

Status: Proposed (Gate 5) · Date: 2026-12-05

## Context
SSRF in image fetchers recurs (imgproxy CVE-2025-24354). Pillow registers 43 decoders (counted in the audit).

## Decision
The service accepts uploaded bytes only and never fetches a URL. `Image.open(formats=['JPEG','PNG','WEBP'])` is used after a magic-byte check. SVG, PDF, EPS, TIFF, GIF and HEIC are rejected.

## Alternatives considered
An allowlisted fetcher with DNS pinning and an egress proxy (complex, post-MVP if ever).

## Consequences
Less convenient for users, but it removes an entire attack class and cuts the enabled decoders from 43 to 3. This is documented as a feature.
