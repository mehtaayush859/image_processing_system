/**
 * Search state lives in the URL (`q`, `similar`, `after`, `before`, `clean`), so a search can be
 * shared, bookmarked and reached with Back. URL values are untrusted: each is validated here and
 * an invalid one is dropped, never sent.
 */
import type { SearchBody } from "@/api/client";

import { isUlid } from "./ids";

export const MAX_QUERY = 200;
export const FIRST_PAGE = 24;
export const MAX_RESULTS = 50; // the API's own limit

export interface SearchState {
  q: string;
  similar: string | null;
  after: string | null; // a day, YYYY-MM-DD, in the user's time zone
  before: string | null; // inclusive: images from that whole day are kept
  clean: boolean; // only images the scanner found nothing in (risk score 0)
}

const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

/** Local midnight at the start of a YYYY-MM-DD day, or null if it is not a real date. */
export function startOfDay(day: string): Date | null {
  const match = DAY.exec(day);
  if (!match) return null;
  const [year, month, date] = [Number(match[1]), Number(match[2]), Number(match[3])];
  const start = new Date(year, month - 1, date);
  const real =
    start.getFullYear() === year && start.getMonth() === month - 1 && start.getDate() === date;
  return real ? start : null;
}

function validDay(value: string | null): string | null {
  return value !== null && startOfDay(value) ? value : null;
}

export function readSearch(params: URLSearchParams): SearchState {
  const similar = params.get("similar");
  return {
    q: (params.get("q") ?? "").trim().slice(0, MAX_QUERY),
    similar: isUlid(similar) ? similar : null,
    after: validDay(params.get("after")),
    before: validDay(params.get("before")),
    clean: params.get("clean") === "1",
  };
}

/** The URL for a state: only the fields that are set, so links stay short. */
export function writeSearch(state: SearchState): URLSearchParams {
  const params = new URLSearchParams();
  if (state.similar) params.set("similar", state.similar);
  else if (state.q) params.set("q", state.q);
  if (state.after) params.set("after", state.after);
  if (state.before) params.set("before", state.before);
  if (state.clean) params.set("clean", "1");
  return params;
}

/** The API request for a state, or null when there is nothing to search for. */
export function toSearchBody(state: SearchState, limit: number): SearchBody | null {
  const target: Partial<SearchBody> = state.similar
    ? { similar_to: state.similar }
    : state.q
      ? { query: state.q }
      : {};
  if (!target.similar_to && !target.query) return null;
  const body: SearchBody = { ...target, limit };
  const after = state.after ? startOfDay(state.after) : null;
  const before = state.before ? startOfDay(state.before) : null;
  if (after) body.created_after = after.toISOString();
  if (before) {
    before.setDate(before.getDate() + 1); // the API's bound is exclusive
    body.created_before = before.toISOString();
  }
  if (state.clean) body.max_risk = 0;
  return body;
}

/** A plain-words reason for one hit, from the ranks the two search methods gave it. */
export function matchReasons(hit: {
  keyword_rank: number | null;
  vector_rank: number | null;
}): string[] {
  const reasons: string[] = [];
  if (hit.keyword_rank !== null) reasons.push(`Text match #${String(hit.keyword_rank)}`);
  if (hit.vector_rank !== null) reasons.push(`Looks similar #${String(hit.vector_rank)}`);
  return reasons;
}
