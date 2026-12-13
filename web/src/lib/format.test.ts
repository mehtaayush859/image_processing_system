import { formatBytes, formatDate, formatPercent, safeNext } from "./format";

it.each([
  [0, "0 B"],
  [1023, "1023 B"],
  [1536, "1.5 KB"],
  [5 * 1024 * 1024, "5.0 MB"],
  [null, "—"],
  [-1, "—"],
  [Number.NaN, "—"],
])("formatBytes(%s) = %s", (bytes, text) => {
  expect(formatBytes(bytes)).toBe(text);
});

it("formatDate tolerates missing and invalid dates", () => {
  expect(formatDate(null)).toBe("—");
  expect(formatDate("not a date")).toBe("—");
  expect(formatDate("2026-12-10T09:00:00Z")).toMatch(/2026/);
});

it("formatPercent clamps", () => {
  expect(formatPercent(0.456)).toBe("46%");
  expect(formatPercent(2)).toBe("100%");
  expect(formatPercent(-1)).toBe("0%");
});

describe("safeNext (no open redirects after sign-in)", () => {
  it.each([
    ["/search?q=x", "/search?q=x"],
    ["/assets/01JF", "/assets/01JF"],
    [null, "/"],
    ["", "/"],
    ["https://evil.example", "/"],
    ["//evil.example", "/"],
    ["/\\evil.example", "/"],
    ["javascript:alert(1)", "/"],
    ["/auth/verify", "/"],
  ])("%s → %s", (next, target) => {
    expect(safeNext(next)).toBe(target);
  });
});
