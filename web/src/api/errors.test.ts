import { ApiError, describeError, networkError, toApiError } from "./errors";

const response = (status: number, headers: Record<string, string> = {}) =>
  new Response(null, { status, headers });

describe("toApiError", () => {
  it("reads the server's error body, request ID and Retry-After", () => {
    const error = toApiError(response(429, { "x-request-id": "r1", "retry-after": "7" }), {
      error: { code: "rate_limited", message: "too many requests" },
    });
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 429,
      code: "rate_limited",
      message: "too many requests",
      requestId: "r1",
      retryAfter: 7,
    });
  });

  it.each([null, "oops", { error: "x" }, { error: { code: 5 } }, {}])(
    "survives an unexpected body (%j)",
    (body) => {
      const error = toApiError(response(502), body);
      expect(error.code).toBe("internal");
      expect(error.message).toBe("request failed (502)");
      expect(error.retryAfter).toBeNull();
    },
  );

  it("keeps a 409 conflict's own message", () => {
    const error = toApiError(response(409), { error: { code: "conflict", message: "in use" } });
    expect(error.code).toBe("conflict");
    expect(describeError(error)).toBe("In use.");
  });

  it("maps unknown codes to internal", () => {
    expect(toApiError(response(400), { error: { code: "nope", message: "m" } }).code).toBe(
      "internal",
    );
  });
});

describe("describeError", () => {
  it.each([
    [new ApiError(429, "rate_limited", "x", null, 3), "Too many requests. Try again in 3s."],
    [new ApiError(429, "rate_limited", "x"), "Too many requests. Try again shortly."],
    [new ApiError(401, "unauthenticated", "x"), "Your session has ended. Please sign in again."],
    [new ApiError(500, "internal", "boom"), "Something went wrong on our side. Please try again."],
    [new ApiError(413, "payload_too_large", "image too large"), "Image too large."],
    [networkError(), "Can't reach SightGuard. Check your connection and try again."],
    [new Error("x"), "Something went wrong. Please try again."],
  ])("%o → %s", (error, text) => {
    expect(describeError(error)).toBe(text);
  });
});
