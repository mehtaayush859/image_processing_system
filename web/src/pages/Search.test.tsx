import { screen, waitFor } from "@testing-library/react";

import { CSRF_HEADER } from "@/api/client";
import { renderApp } from "@/test/render";
import { apiError, asset, json, ME, mockApi, png } from "@/test/server";

const hit = asset();

it("searches by text and shows ranked results", async () => {
  const server = mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/search": json({
      items: [{ asset: hit, score: 0.83, vector_rank: 1, keyword_rank: 2 }],
      rankers: ["vector", "keyword"],
    }),
    [`GET /v1/assets/${hit.id}/content`]: () => png(),
  });
  const { user, router } = renderApp("/search");
  await user.type(await screen.findByRole("searchbox"), "invoice total");
  await user.click(screen.getByRole("button", { name: "Search" }));
  expect(await screen.findByText("match 83%")).toBeInTheDocument();
  expect(screen.getByText(/ranked by vector \+ keyword/)).toBeInTheDocument();
  const [call] = server.find("POST /v1/search");
  expect(call?.body).toEqual({ query: "invoice total", limit: 24 });
  expect(call?.headers.get(CSRF_HEADER)).toBe(ME.csrf_token);
  expect(router.state.location.search).toBe("?q=invoice+total"); // shareable, back-button friendly
});

it("runs a similar-image search from the URL", async () => {
  const server = mockApi({
    "GET /v1/me": json(ME),
    "POST /v1/search": json({ items: [], rankers: ["vector"] }),
  });
  renderApp(`/search?similar=${hit.id}`);
  expect(await screen.findByText("No matches")).toBeInTheDocument();
  expect(server.find("POST /v1/search")[0]?.body).toEqual({ similar_to: hit.id, limit: 24 });
  expect(screen.getByRole("link", { name: hit.id })).toHaveAttribute("href", `/assets/${hit.id}`);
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
