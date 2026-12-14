import { screen, within } from "@testing-library/react";

import { renderApp } from "@/test/render";
import { apiError, json, ME, mockApi } from "@/test/server";

const signedOut = () => apiError(401, "unauthenticated", "not signed in");
const noAssets = () => json({ items: [], next_cursor: null });
const HEADLINE = "Guard what your AI models see";

it("shows signed-out visitors the landing page at /", async () => {
  mockApi({ "GET /v1/me": signedOut() });
  const { router } = renderApp("/");
  expect(await screen.findByRole("heading", { level: 1, name: HEADLINE })).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/");
  for (const section of [
    "Images can carry hidden orders",
    "Every upload is scanned before AI sees it",
    "Search, ask, edit and automate",
    "Four steps, in the same order, for every image",
    "Every image is hostile until proven clean",
    "Use it from your code or your agent",
    "Give your AI a safer view",
  ]) {
    expect(screen.getByRole("heading", { level: 2, name: section })).toBeInTheDocument();
  }
  const nav = screen.getByRole("navigation", { name: "Page sections" });
  expect(within(nav).getByRole("link", { name: "Security" })).toHaveAttribute("href", "#security");
  expect(screen.getByRole("link", { name: "Get started" })).toHaveAttribute("href", "#get-started");
  for (const link of screen.getAllByRole("link", { name: "Sign in" })) {
    expect(link).toHaveAttribute("href", "/sign-in");
  }
});

it("links to the source with no opener or referrer", async () => {
  mockApi({ "GET /v1/me": signedOut() });
  renderApp("/");
  await screen.findByRole("heading", { level: 1, name: HEADLINE });
  const links = screen.getAllByRole("link", { name: /source/i });
  expect(links).toHaveLength(2);
  for (const source of links) {
    expect(source).toHaveAttribute("target", "_blank");
    expect(source).toHaveAttribute("rel", "noopener noreferrer");
  }
});

it("sums the product up in four highlights, with no FAQ", async () => {
  mockApi({ "GET /v1/me": signedOut() });
  renderApp("/");
  const highlights = await screen.findByRole("region", { name: "SightGuard at a glance" });
  expect(within(highlights).getAllByRole("listitem")).toHaveLength(4);
  expect(within(highlights).getByText("No passwords")).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "FAQ" })).not.toBeInTheDocument();
});

it("validates the hero form before calling the API", async () => {
  const server = mockApi({ "GET /v1/me": signedOut() });
  const { user } = renderApp("/");
  await user.type(await screen.findByLabelText("Email"), "nope");
  await user.click(screen.getByRole("button", { name: "Email me a link" }));
  expect(screen.getByText("Enter a valid email address")).toBeInTheDocument();
  expect(server.find("POST /v1/auth/magic-link")).toHaveLength(0);
});

it("requests a link from the hero, then opens the library once signed in", async () => {
  let signedIn = false;
  const server = mockApi({
    "GET /v1/me": () => (signedIn ? json(ME) : signedOut()),
    "POST /v1/auth/magic-link": json({ status: "sent", message: "x" }, 202),
    "GET /v1/assets": noAssets(),
  });
  const { user, router } = renderApp("/");
  await user.type(await screen.findByLabelText("Email"), " ada@example.com ");
  await user.click(screen.getByRole("button", { name: "Email me a link" }));

  // The landing page keeps its own h1; the sent step is a section heading.
  expect(
    await screen.findByRole("heading", { level: 2, name: "Check your email" }),
  ).toBeInTheDocument();
  expect(server.find("POST /v1/auth/magic-link")[0]?.body).toEqual({ email: "ada@example.com" });

  signedIn = true;
  await user.click(screen.getByRole("button", { name: "I've opened the link" }));
  expect(await screen.findByRole("heading", { name: "Your images" })).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/");
});

it("shows signed-in users their library at /", async () => {
  mockApi({ "GET /v1/me": json(ME), "GET /v1/assets": noAssets() });
  renderApp("/");
  expect(await screen.findByRole("heading", { name: "Your images" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: HEADLINE })).not.toBeInTheDocument();
});

it("shows a failed account check as an error, not as signed out", async () => {
  mockApi({ "GET /v1/me": apiError(503, "unavailable", "database unavailable") });
  renderApp("/");
  expect(await screen.findByText("Can't load your account")).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: HEADLINE })).not.toBeInTheDocument();
});

it("still sends signed-out deep links to sign in", async () => {
  mockApi({ "GET /v1/me": signedOut() });
  const { router } = renderApp("/search");
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  expect(router.state.location.search).toBe("?next=%2Fsearch");
});
