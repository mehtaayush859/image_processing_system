import {
  matchReasons,
  readSearch,
  startOfDay,
  toSearchBody,
  writeSearch,
  type SearchState,
} from "./searchState";

const ID = "01JF0000000000000000000001";
const EMPTY: SearchState = { q: "", similar: null, after: null, before: null, clean: false };

it("reads every field from the URL", () => {
  const state = readSearch(
    new URLSearchParams(`q=+invoice+&after=2026-01-02&before=2026-02-03&clean=1&similar=${ID}`),
  );
  expect(state).toEqual({
    q: "invoice",
    similar: ID,
    after: "2026-01-02",
    before: "2026-02-03",
    clean: true,
  });
});

it("drops URL values that are not valid", () => {
  const state = readSearch(
    new URLSearchParams(
      `q=${"a".repeat(300)}&similar=../x&after=2026-02-30&before=tomorrow&clean=yes`,
    ),
  );
  expect(state).toEqual({ ...EMPTY, q: "a".repeat(200) });
});

it.each([
  ["2026-01-31", true],
  ["2024-02-29", true], // leap day
  ["2026-02-29", false],
  ["2026-13-01", false],
  ["2026-1-1", false],
  ["", false],
])("startOfDay(%j) is a date: %j", (day, real) => {
  expect(startOfDay(day) !== null).toBe(real);
});

it("starts the day at local midnight", () => {
  const start = startOfDay("2026-03-04");
  expect([start?.getHours(), start?.getMinutes(), start?.getDate()]).toEqual([0, 0, 4]);
});

it("writes only the fields that are set, and a similar search wins over words", () => {
  expect(writeSearch({ ...EMPTY, q: "car" }).toString()).toBe("q=car");
  expect(writeSearch({ ...EMPTY, q: "car", similar: ID, clean: true }).toString()).toBe(
    `similar=${ID}&clean=1`,
  );
  expect(writeSearch({ ...EMPTY, after: "2026-01-01", before: "2026-01-02" }).toString()).toBe(
    "after=2026-01-01&before=2026-01-02",
  );
});

it("round-trips through the URL", () => {
  const state: SearchState = {
    q: "red car",
    similar: null,
    after: "2026-01-01",
    before: "2026-06-30",
    clean: true,
  };
  expect(readSearch(writeSearch(state))).toEqual(state);
});

it("has no request without words or an image to match", () => {
  expect(toSearchBody({ ...EMPTY, clean: true, after: "2026-01-01" }, 24)).toBeNull();
});

it("builds the request, with the end day included", () => {
  const body = toSearchBody(
    { q: "invoice", similar: null, after: "2026-01-02", before: "2026-01-02", clean: true },
    24,
  );
  expect(body).toEqual({
    query: "invoice",
    limit: 24,
    created_after: new Date(2026, 0, 2).toISOString(),
    created_before: new Date(2026, 0, 3).toISOString(),
    max_risk: 0,
  });
});

it("asks for a similar search without the words", () => {
  expect(toSearchBody({ ...EMPTY, q: "ignored", similar: ID }, 50)).toEqual({
    similar_to: ID,
    limit: 50,
  });
});

it("explains why each hit matched", () => {
  expect(matchReasons({ keyword_rank: 2, vector_rank: 1 })).toEqual([
    "Text match #2",
    "Looks similar #1",
  ]);
  expect(matchReasons({ keyword_rank: null, vector_rank: 3 })).toEqual(["Looks similar #3"]);
  expect(matchReasons({ keyword_rank: null, vector_rank: null })).toEqual([]);
});
