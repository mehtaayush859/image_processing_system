/**
 * The transform builder's model: steps the user adds, turned into the `spec` field that
 * `POST /v1/transform` takes.
 *
 * The spec is a JSON string inside a multipart form, so OpenAPI cannot type it. These types
 * mirror `TransformSpecIn` in `src/sightguard/api/rest/schemas.py`; the server validates strictly
 * (unknown fields are refused) and the Playwright suite runs this page against the real API.
 * Limits here are for a helpful form only: the server enforces its own.
 */

export type Step =
  | { op: "rotate"; degrees_cw: 90 | 180 | 270 }
  | { op: "flip"; axis: "horizontal" | "vertical" }
  | { op: "grayscale" }
  | { op: "resize"; width: number; height: number };

export interface Thumbnail {
  max_width: number;
  max_height: number;
}

export interface TransformSpec {
  ops: Step[];
  thumbnail?: Thumbnail;
}

/** The server's default `Limits` (imaging/model.py): ops per request and pixels per side. */
export const MAX_STEPS = 10;
export const MAX_SIDE = 8192;
export const DEFAULT_THUMBNAIL_SIDE = 256;

export function toSpec(steps: readonly Step[], thumbnail: Thumbnail | null): TransformSpec {
  return thumbnail ? { ops: [...steps], thumbnail } : { ops: [...steps] };
}

export function describeStep(step: Step): string {
  switch (step.op) {
    case "rotate":
      return `Rotate ${String(step.degrees_cw)}° clockwise`;
    case "flip":
      return step.axis === "horizontal" ? "Flip horizontally" : "Flip vertically";
    case "grayscale":
      return "Grayscale";
    case "resize":
      return `Resize to ${String(step.width)} × ${String(step.height)}`;
  }
}

/** A side length typed by the user: a whole number of pixels within the server's limit. */
export function parseSide(text: string): number | null {
  if (!/^\d{1,5}$/.test(text.trim())) return null;
  const value = Number(text);
  return value >= 1 && value <= MAX_SIDE ? value : null;
}

/** Decode the API's base64 PNG into a Blob (never a data: URL, so the CSP stays strict). */
export function pngFromBase64(data: string): Blob {
  const binary = atob(data);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type: "image/png" });
}
