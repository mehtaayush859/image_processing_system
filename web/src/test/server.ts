/**
 * A tiny in-test API: route by "METHOD /path" to a handler, record every request.
 * No network, no extra dependency; unknown routes fail the test loudly.
 */
import { vi } from "vitest";

import type { Asset, Me } from "@/api/client";

export interface Recorded {
  method: string;
  path: string;
  search: string;
  headers: Headers;
  body: unknown;
}

type Reply = Response | Promise<Response>;
type Handler = (req: Recorded) => Reply;

export function json(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

export function apiError(
  status: number,
  code: string,
  message: string,
  headers: Record<string, string> = {},
): Response {
  return json({ error: { code, message } }, status, { "x-request-id": "req-123", ...headers });
}

export const noContent = (): Response => new Response(null, { status: 204 });

/** Open sign-up unless a test says otherwise: most tests are not about who may sign up. */
export const OPEN_SIGNUP = { signup: "open", contact_email: null } as const;

export function mockApi(routes: Record<string, Handler | Response>) {
  const calls: Recorded[] = [];
  const allRoutes: Record<string, Handler | Response> = {
    "GET /v1/auth/config": json(OPEN_SIGNUP),
    ...routes,
  };
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    // A multipart body is recorded as is: Node's Request rejects jsdom's FormData (jsdom 31.3).
    const form = init?.body instanceof FormData ? init.body : null;
    const request =
      input instanceof Request
        ? input
        : new Request(
            new URL(String(input), "http://localhost:3000"),
            form ? { ...init, body: null } : init,
          );
    const url = new URL(request.url);
    let body: unknown = form;
    const type = request.headers.get("content-type") ?? "";
    if (!form && type.includes("application/json")) body = await request.clone().json();
    const recorded: Recorded = {
      method: request.method,
      path: url.pathname,
      search: url.search,
      headers: request.headers,
      body,
    };
    calls.push(recorded);
    const key = `${request.method} ${url.pathname}`;
    const route = allRoutes[key];
    if (route === undefined) throw new Error(`unexpected request: ${key}`);
    return route instanceof Response ? route.clone() : route(recorded);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { calls, find: (key: string) => calls.filter((c) => `${c.method} ${c.path}` === key) };
}

export const ME: Me = {
  email: "ada@example.com",
  created_at: "2026-12-01T10:00:00Z",
  session_expires_at: "2026-12-19T10:00:00Z",
  csrf_token: "c".repeat(64),
  scopes: ["transform", "assets:read", "assets:write", "search", "ask"],
};

let seq = 0;
export function asset(overrides: Partial<Asset> = {}): Asset {
  seq += 1;
  return {
    id: `01JF${String(seq).padStart(22, "0")}`,
    status: "ready",
    status_reason: null,
    source_format: "jpeg",
    sha256: "a".repeat(64),
    width: 800,
    height: 600,
    size_bytes: 123_456,
    content_sha256: "b".repeat(64),
    captured_at: null,
    created_at: "2026-12-10T09:00:00Z",
    ...overrides,
  };
}

export const png = (): Response =>
  new Response(new Blob([new Uint8Array([137, 80, 78, 71])], { type: "image/png" }), {
    headers: { "content-type": "image/png" },
  });
