import { screen, waitFor, within } from "@testing-library/react";

import { CSRF_HEADER } from "@/api/client";
import { renderApp } from "@/test/render";
import { apiError, asset, json, ME, mockApi, png } from "@/test/server";

const ready = asset({ status: "ready" });
const scanning = asset({ status: "received", width: null, height: null, size_bytes: null });
const quarantined = asset({ status: "quarantined", status_reason: "prompt_injection" });

function library(items = [ready, scanning, quarantined], next: string | null = null) {
  return {
    "GET /v1/me": json(ME),
    "GET /v1/assets": json({ items, next_cursor: next }),
    [`GET /v1/assets/${ready.id}/content`]: () => png(),
  };
}

it("shows every image with its status, and previews only ready ones", async () => {
  const server = mockApi(library());
  renderApp("/");
  const tiles = await screen.findAllByRole("link", { name: /Open image/ });
  expect(tiles).toHaveLength(3);
  expect(within(tiles[0] as HTMLElement).getByText("Ready")).toBeInTheDocument();
  expect(within(tiles[1] as HTMLElement).getByText("Processing")).toBeInTheDocument();
  expect(within(tiles[2] as HTMLElement).getByText("Quarantined")).toBeInTheDocument();
  await waitFor(() => {
    expect(server.find(`GET /v1/assets/${ready.id}/content`)).toHaveLength(1);
  });
  expect(server.calls.some((c) => c.path.includes(quarantined.id))).toBe(false);
  expect(tiles[0]).toHaveAttribute("href", `/assets/${ready.id}`);
});

it("filters by status", async () => {
  mockApi(library());
  const { user } = renderApp("/");
  await screen.findAllByRole("link", { name: /Open image/ });
  await user.click(screen.getByRole("button", { name: "Quarantined" }));
  expect(screen.getByRole("button", { name: "Quarantined" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );
  expect(screen.getAllByRole("link", { name: /Open image/ })).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "Rejected" }));
  expect(screen.getByText("Nothing matches this filter")).toBeInTheDocument();
});

it("explains an empty library", async () => {
  mockApi(library([]));
  renderApp("/");
  expect(await screen.findByText("No images yet")).toBeInTheDocument();
});

it("uploads each chosen file as multipart with the CSRF token, then refreshes", async () => {
  const server = mockApi({
    ...library([]),
    "POST /v1/assets": () => json(asset({ status: "received" }), 202),
  });
  const { user } = renderApp("/");
  await screen.findByText("No images yet");
  const files = [
    new File(["a"], "one.png", { type: "image/png" }),
    new File(["b"], "two.jpg", { type: "image/jpeg" }),
  ];
  await user.upload(screen.getByTestId("file-input"), files);
  await waitFor(() => {
    expect(server.find("POST /v1/assets")).toHaveLength(2);
  });
  const [first] = server.find("POST /v1/assets");
  expect(first?.headers.get(CSRF_HEADER)).toBe(ME.csrf_token);
  expect((first?.body as FormData).get("image")).toBeInstanceOf(File);
  await waitFor(() => {
    expect(server.find("GET /v1/assets").length).toBeGreaterThan(1);
  });
});

it("lists files the server refused, with the reason", async () => {
  mockApi({
    ...library([]),
    "POST /v1/assets": apiError(415, "unsupported_format", "unsupported image format"),
  });
  const { user } = renderApp("/");
  await screen.findByText("No images yet");
  await user.upload(
    screen.getByTestId("file-input"),
    new File(["x"], "doc.png", { type: "image/png" }),
  );
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Some images weren't uploaded");
  expect(alert).toHaveTextContent("doc.png: Unsupported image format.");
});

it("accepts dropped files", async () => {
  const server = mockApi({
    ...library([]),
    "POST /v1/assets": () => json(asset(), 202),
  });
  renderApp("/");
  const zone = (await screen.findByText("Drop images here")).parentElement as HTMLElement;
  const file = new File(["a"], "drop.png", { type: "image/png" });
  const { fireEvent } = await import("@testing-library/react");
  fireEvent.dragOver(zone, { dataTransfer: { files: [file] } });
  fireEvent.drop(zone, { dataTransfer: { files: [file] } });
  await waitFor(() => {
    expect(server.find("POST /v1/assets")).toHaveLength(1);
  });
});

it("pages with Load more", async () => {
  const second = asset();
  const server = mockApi({
    "GET /v1/me": json(ME),
    "GET /v1/assets": (req) =>
      req.search.includes("cursor=")
        ? json({ items: [second], next_cursor: null })
        : json({ items: [quarantined], next_cursor: "abc" }),
    [`GET /v1/assets/${second.id}/content`]: () => png(),
  });
  const { user } = renderApp("/");
  await user.click(await screen.findByRole("button", { name: "Load more" }));
  await waitFor(() => {
    expect(screen.getAllByRole("link", { name: /Open image/ })).toHaveLength(2);
  });
  expect(server.find("GET /v1/assets")[1]?.search).toContain("cursor=abc");
  expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
});

it("a 401 mid-session shows the signed-out home page, with sign-in", async () => {
  let expired = false;
  mockApi({
    "GET /v1/me": () => (expired ? apiError(401, "unauthenticated", "not signed in") : json(ME)),
    "GET /v1/assets": () =>
      expired
        ? apiError(401, "unauthenticated", "not signed in")
        : json({ items: [], next_cursor: null }),
  });
  const { router, client } = renderApp("/");
  await screen.findByText("No images yet");
  expired = true;
  await client.refetchQueries({ queryKey: ["assets"] });
  expect(
    await screen.findByRole("heading", { level: 1, name: "Guard what your AI models see" }),
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Email me a link" })).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/");
});

it("shows a load failure with its request ID", async () => {
  mockApi({
    "GET /v1/me": json(ME),
    "GET /v1/assets": apiError(500, "internal", "internal error"),
  });
  renderApp("/");
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Can't load your images");
  expect(alert).toHaveTextContent("req-123");
});
