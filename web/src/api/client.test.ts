import { mockApi, json, noContent } from "@/test/server";

import { api, CSRF_HEADER, rawFetch, setCsrfToken, unwrap } from "./client";
import { ApiError } from "./errors";

describe("CSRF header", () => {
  it("is sent on unsafe requests only, once a session is known", async () => {
    const server = mockApi({
      "GET /v1/keys": json({ items: [] }),
      "POST /v1/auth/logout": noContent(),
    });
    await unwrap(api.POST("/v1/auth/logout"));
    expect(server.calls[0]?.headers.get(CSRF_HEADER)).toBeNull();

    setCsrfToken("t0ken");
    await unwrap(api.GET("/v1/keys"));
    await unwrap(api.POST("/v1/auth/logout"));
    expect(server.find("GET /v1/keys")[0]?.headers.get(CSRF_HEADER)).toBeNull();
    expect(server.find("POST /v1/auth/logout")[1]?.headers.get(CSRF_HEADER)).toBe("t0ken");
  });

  it("is added to raw requests too", async () => {
    setCsrfToken("t0ken");
    const server = mockApi({ "POST /v1/assets": json({}, 202) });
    await rawFetch("/v1/assets", { method: "POST", body: new FormData() });
    expect(server.calls[0]?.headers.get(CSRF_HEADER)).toBe("t0ken");
  });
});

describe("errors", () => {
  it("turns an error response into an ApiError", async () => {
    mockApi({
      "GET /v1/me": json({ error: { code: "unauthenticated", message: "not signed in" } }, 401),
    });
    await expect(unwrap(api.GET("/v1/me"))).rejects.toMatchObject({
      status: 401,
      code: "unauthenticated",
    });
  });

  it("turns a failed connection into a network ApiError", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(unwrap(api.GET("/v1/me"))).rejects.toMatchObject({ code: "network", status: 0 });
    await expect(rawFetch("/v1/assets")).rejects.toBeInstanceOf(ApiError);
  });

  it("raw requests survive a non-JSON error body", async () => {
    mockApi({
      "GET /v1/assets/x/content": new Response("<html>bad gateway</html>", { status: 502 }),
    });
    await expect(rawFetch("/v1/assets/x/content")).rejects.toMatchObject({
      status: 502,
      code: "internal",
    });
  });
});
