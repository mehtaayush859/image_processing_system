import { fireEvent, screen, waitFor } from "@testing-library/react";

import { CSRF_HEADER } from "@/api/client";
import { renderApp } from "@/test/render";
import { apiError, asset, json, ME, mockApi, png } from "@/test/server";

const hit = asset();
const other = asset();

function results(n: number, rankers = ["vector", "keyword"]) {
  return json({
    items: Array.from({ length: n }, (_, i) => ({
      asset: asset(),
      score: 0.03,
      vector_rank: i + 1,
      keyword_rank: null,
    })),
    rankers,
  });
}

it("searches by text and says why each image matched", async () => {
  const server = mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/search": json({
      items: [
        { asset: hit, score: 0.032, vector_rank: 1, keyword_rank: 2 },
        { asset: other, score: 0.016, vector_rank: null, keyword_rank: 1 },
      ],
      rankers: ["vector", "keyword"],
    }),
    [`GET /v1/assets/${hit.id}/content`]: () => png(),
    [`GET /v1/assets/${other.id}/content`]: () => png(),
  });
  const { user, router } = renderApp("/search");
  await user.type(await screen.findByRole("searchbox"), "invoice total");
  await user.click(screen.getByRole("button", { name: "Search" }));
  expect(await screen.findByText("Text match #2 · Looks similar #1")).toBeInTheDocument();
  expect(screen.getByText("Text match #1")).toBeInTheDocument();
  expect(screen.getByText("2 result(s), best first")).toBeInTheDocument();
  const [call] = server.find("POST /v1/search");
  expect(call?.body).toEqual({ query: "invoice total", limit: 24 });
  expect(call?.headers.get(CSRF_HEADER)).toBe(ME.csrf_token);
  expect(router.state.location.search).toBe("?q=invoice+total"); // shareable, back-button friendly
  expect(screen.getByRole("link", { name: `Find similar to image ${hit.id}` })).toHaveAttribute(
    "href",
    `/search?similar=${hit.id}`,
  );
  expect(screen.queryByText(/not enabled/)).not.toBeInTheDocument();
});

it("sends the filters from the URL, with the end day included", async () => {
  const server = mockApi({ "GET /v1/me": json(ME), "POST /v1/search": results(1) });
  renderApp("/search?q=car&after=2026-01-02&before=2026-01-31&clean=1");
  await screen.findByText("1 result(s), best first");
  expect(server.find("POST /v1/search")[0]?.body).toEqual({
    query: "car",
    limit: 24,
    created_after: new Date(2026, 0, 2).toISOString(),
    created_before: new Date(2026, 1, 1).toISOString(),
    max_risk: 0,
  });
  expect(screen.getByRole("searchbox")).toHaveValue("car");
  expect(screen.getByLabelText("Uploaded from")).toHaveValue("2026-01-02");
  expect(screen.getByRole("checkbox", { name: /no scanner findings/ })).toBeChecked();
});

it("puts filters in the URL and clears them", async () => {
  mockApi({ "GET /v1/me": json(ME), "POST /v1/search": results(1) });
  const { user, router } = renderApp("/search?q=car");
  await screen.findByText("1 result(s), best first");
  fireEvent.change(screen.getByLabelText("Uploaded from"), { target: { value: "2026-03-01" } });
  fireEvent.change(screen.getByLabelText("Uploaded until"), { target: { value: "2026-02-01" } });
  await user.click(screen.getByRole("checkbox", { name: /no scanner findings/ }));
  expect(router.state.location.search).toBe("?q=car&after=2026-03-01&before=2026-02-01&clean=1");
  expect(screen.getByText("Must be on or after the start date")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Clear filters" }));
  expect(router.state.location.search).toBe("?q=car");
  expect(screen.queryByRole("button", { name: "Clear filters" })).not.toBeInTheDocument();
});

it("drops filter values that are not real dates", async () => {
  const server = mockApi({ "GET /v1/me": json(ME), "POST /v1/search": results(0) });
  renderApp("/search?q=car&after=2026-02-30&clean=true");
  await screen.findByText("No matches");
  expect(server.find("POST /v1/search")[0]?.body).toEqual({ query: "car", limit: 24 });
});

it("does not search with filters alone", async () => {
  const server = mockApi({ "GET /v1/me": json(ME) });
  renderApp("/search?clean=1");
  await screen.findByRole("searchbox");
  expect(server.find("POST /v1/search")).toHaveLength(0);
});

it("shows more results up to the API's limit, then suggests narrowing", async () => {
  const server = mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/search": (call) => results((call.body as { limit: number }).limit === 50 ? 50 : 24),
  });
  const { user } = renderApp("/search?q=receipt");
  await screen.findByText("24 result(s), best first");
  await user.click(screen.getByRole("button", { name: "Show more results" }));
  expect(await screen.findByText("50 result(s), best first")).toBeInTheDocument();
  expect(server.find("POST /v1/search").map((c) => (c.body as { limit: number }).limit)).toEqual([
    24, 50,
  ]);
  expect(screen.getByText(/Showing the top 50/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Show more results" })).not.toBeInTheDocument();
});

it("offers no more results when the first page was not full", async () => {
  mockApi({ "GET /v1/me": json(ME), "POST /v1/search": results(3) });
  renderApp("/search?q=receipt");
  await screen.findByText("3 result(s), best first");
  expect(screen.queryByRole("button", { name: "Show more results" })).not.toBeInTheDocument();
});

it("says so when image similarity is off, and offers no similar links", async () => {
  mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/search": json({
      items: [{ asset: hit, score: 0.016, vector_rank: null, keyword_rank: 1 }],
      rankers: ["keyword"],
    }),
    [`GET /v1/assets/${hit.id}/content`]: () => png(),
  });
  renderApp("/search?q=invoice");
  expect(await screen.findByText(/Image similarity is not enabled/)).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: /Find similar/ })).not.toBeInTheDocument();
});

it("runs a similar-image search from the URL, keeping the filters", async () => {
  const server = mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/search": json({ items: [], rankers: ["vector"] }),
  });
  renderApp(`/search?similar=${hit.id}&clean=1`);
  expect(await screen.findByText("No matches")).toBeInTheDocument();
  expect(server.find("POST /v1/search")[0]?.body).toEqual({
    similar_to: hit.id,
    limit: 24,
    max_risk: 0,
  });
  expect(screen.getByRole("link", { name: hit.id })).toHaveAttribute("href", `/assets/${hit.id}`);
});

it("leaves a similar search when new words are searched", async () => {
  mockApi({ "GET /v1/me": json(ME), "POST /v1/search": results(0) });
  const { user, router } = renderApp(`/search?similar=${hit.id}`);
  await screen.findByText("No matches");
  await user.type(screen.getByRole("searchbox"), "boat");
  await user.click(screen.getByRole("button", { name: "Search" }));
  await waitFor(() => {
    expect(router.state.location.search).toBe("?q=boat");
  });
});

it("refills the search box on Back", async () => {
  mockApi({ "GET /v1/me": json(ME), "POST /v1/search": results(0) });
  const { user, router } = renderApp("/search?q=first");
  await screen.findByText("No matches");
  const box = screen.getByRole("searchbox");
  await user.clear(box);
  await user.type(box, "second");
  await user.click(screen.getByRole("button", { name: "Search" }));
  await waitFor(() => {
    expect(router.state.location.search).toBe("?q=second");
  });
  await router.navigate(-1);
  await waitFor(() => {
    expect(screen.getByRole("searchbox")).toHaveValue("first");
  });
});

it("ignores a malformed similar ID", async () => {
  const server = mockApi({ "GET /v1/me": json(ME) });
  renderApp("/search?similar=../../etc");
  await screen.findByRole("searchbox");
  expect(server.find("POST /v1/search")).toHaveLength(0);
});

it("shows search errors", async () => {
  mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/search": apiError(409, "not_ready", "asset has no image embedding"),
  });
  renderApp(`/search?similar=${hit.id}`);
  await waitFor(() => {
    expect(screen.getByRole("alert")).toHaveTextContent("Asset has no image embedding.");
  });
});
