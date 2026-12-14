/** One error type for every failed API call, built from the server's `{"error": {...}}` body. */

export type ErrorCode =
  | "invalid_request"
  | "unauthenticated"
  | "permission_denied"
  | "not_found"
  | "not_ready"
  | "rate_limited"
  | "quota_exceeded"
  | "conflict"
  | "payload_too_large"
  | "unsupported_format"
  | "corrupt_image"
  | "limit_exceeded"
  | "resource_exhausted"
  | "busy"
  | "unavailable"
  | "internal"
  | "network";

const KNOWN = new Set<string>([
  "invalid_request",
  "unauthenticated",
  "permission_denied",
  "not_found",
  "not_ready",
  "rate_limited",
  "quota_exceeded",
  "conflict",
  "payload_too_large",
  "unsupported_format",
  "corrupt_image",
  "limit_exceeded",
  "resource_exhausted",
  "busy",
  "unavailable",
  "internal",
]);

export class ApiError extends Error {
  override readonly name = "ApiError";

  constructor(
    readonly status: number,
    readonly code: ErrorCode,
    message: string,
    readonly requestId: string | null = null,
    readonly retryAfter: number | null = null,
  ) {
    super(message);
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

/** Map a failed response (and its parsed body, if any) to an ApiError. Never throws. */
export function toApiError(response: Response, body: unknown): ApiError {
  const detail = isRecord(body) && isRecord(body["error"]) ? body["error"] : null;
  const rawCode = detail && typeof detail["code"] === "string" ? detail["code"] : "";
  const code: ErrorCode = KNOWN.has(rawCode) ? (rawCode as ErrorCode) : "internal";
  const message =
    detail && typeof detail["message"] === "string"
      ? detail["message"]
      : `request failed (${response.status})`;
  const retry = Number(response.headers.get("retry-after"));
  return new ApiError(
    response.status,
    code,
    message,
    response.headers.get("x-request-id"),
    Number.isFinite(retry) && retry > 0 ? retry : null,
  );
}

export const networkError = (): ApiError =>
  new ApiError(0, "network", "Can't reach SightGuard. Check your connection and try again.");

/** A sentence for people. Server messages are fixed strings, so they are safe to show as text. */
export function describeError(error: unknown): string {
  if (!(error instanceof ApiError)) return "Something went wrong. Please try again.";
  switch (error.code) {
    case "rate_limited":
      return error.retryAfter
        ? `Too many requests. Try again in ${error.retryAfter}s.`
        : "Too many requests. Try again shortly.";
    case "unauthenticated":
      return "Your session has ended. Please sign in again.";
    case "internal":
      return "Something went wrong on our side. Please try again.";
    default: {
      const text = error.message.charAt(0).toUpperCase() + error.message.slice(1);
      return /[.!?]$/.test(text) ? text : `${text}.`;
    }
  }
}
