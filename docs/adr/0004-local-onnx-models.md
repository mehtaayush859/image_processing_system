# ADR-0004: Local ONNX models for embeddings, OCR and injection classification

Status: Proposed (Gate 5) · Date: 2026-12-05

## Context
AI features must be free, offline-capable and CPU-only, and fit about 1–1.5 GB RAM.

## Decision
onnxruntime 1.32 with no torch in the runtime image. CLIP ViT-B-32 via fastembed 0.9.1 (512-d, image + text). RapidOCR 3.10.0. protectai/deberta-v3-base-prompt-injection-v2 (ONNX, Apache-2.0) together with a rules engine. Model files are pinned by revision and SHA-256 and downloaded at build time, never at request time.

## Alternatives considered
SigLIP2 (better recall, about 3 GB RAM). Cloud vision APIs (cost, data leaves the host). Tesseract (system dependency, kept as fallback). Prompt Guard 2 (gated licence).

## Consequences
CLIP B-32 recall is modest, which is acceptable for thin B and will be measured. RAM figures are estimates *to be measured* at M4. A model-integrity check reduces supply-chain risk.
