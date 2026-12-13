/**
 * The typed API client. Types come from the server's OpenAPI document (`npm run openapi`).
 *
 * Auth is the HttpOnly session cookie (the browser sends it; scripts cannot read it). Unsafe
 * requests carry the CSRF token from /v1/me, which is held in memory only, never in storage.
 */
import createClient, { type Middleware } from "openapi-fetch";

import { networkError, toApiError } from "./errors";
import type { components, paths } from "./schema";

export type Asset = components["schemas"]["AssetOut"];
export type AssetPage = components["schemas"]["AssetPageOut"];
export type ScanReport = components["schemas"]["ScanReportOut"];
export type Finding = components["schemas"]["FindingOut"];
export type SearchBody = components["schemas"]["SearchIn"];
export type SearchResult = components["schemas"]["SearchOut"];
export type Answer = components["schemas"]["AskOut"];
export type Me = components["schemas"]["MeOut"];
export type ApiKey = components["schemas"]["KeyOut"];
export type NewKey = components["schemas"]["KeyIn"];
export type CreatedKey = components["schemas"]["CreatedKeyOut"];
export type TransformOut = components["schemas"]["TransformOut"];
export type AgentRun = components["schemas"]["AgentRunOut"];
export type AgentRunList = components["schemas"]["AgentRunListOut"];
export type AgentStep = components["schemas"]["AgentStepOut"];
export type PendingCall = components["schemas"]["PendingCallOut"];
export type KeyScope = NewKey["scopes"][number];
export type AssetStatus = "received" | "ready" | "quarantined" | "rejected";

export const CSRF_HEADER = "X-CSRF-Token";
const SAFE = new Set(["GET", "HEAD", "OPTIONS"]);

let csrfToken: string | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

function withCsrf(headers: Headers, method: string): void {
  if (!SAFE.has(method.toUpperCase()) && csrfToken) headers.set(CSRF_HEADER, csrfToken);
}

const csrf: Middleware = {
  onRequest({ request }) {
    withCsrf(request.headers, request.method);
    return request;
  },
};

export const api = createClient<paths>({
  baseUrl: globalThis.location.origin,
  credentials: "same-origin",
  fetch: (request) => globalThis.fetch(request), // resolved per call, not captured at load
});
api.use(csrf);

type Result<T> = Promise<{ data?: T; error?: unknown; response: Response }>;

/** Await an openapi-fetch call: the data on success, an ApiError otherwise. */
export async function unwrap<T>(call: Result<T>): Promise<T> {
  let result: Awaited<Result<T>>;
  try {
    result = await call;
  } catch {
    throw networkError();
  }
  if (!result.response.ok) throw toApiError(result.response, result.error);
  return result.data as T;
}

/** Raw fetch for what OpenAPI cannot type (multipart uploads, binary downloads). */
export async function rawFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  withCsrf(headers, init.method ?? "GET");
  let response: Response;
  try {
    response = await fetch(path, { ...init, headers, credentials: "same-origin" });
  } catch {
    throw networkError();
  }
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    throw toApiError(response, body);
  }
  return response;
}
