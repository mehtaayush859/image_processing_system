import { screen, waitFor } from "@testing-library/react";

import { renderApp } from "@/test/render";
import { apiError, json, ME, mockApi } from "@/test/server";

const signedOut = () => apiError(401, "unauthenticated", "not signed in");

it("sends unauthenticated visitors to sign in, keeping where they were going", async () => {
  mockApi({ "GET /v1/me": signedOut() });
  const { router } = renderApp("/keys");
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  expect(router.state.location.pathname).toBe("/sign-in");
  expect(router.state.location.search).toBe("?next=%2Fkeys");
});

it("validates the address before calling the API", async () => {
  const server = mockApi({ "GET /v1/me": signedOut() });
  const { user } = renderApp("/sign-in");
  await user.type(await screen.findByLabelText("Email"), "not-an-email");
  await user.click(screen.getByRole("button", { name: "Email me a link" }));
  expect(screen.getByText("Enter a valid email address")).toBeInTheDocument();
  expect(screen.getByLabelText("Email")).toHaveAttribute("aria-invalid", "true");
  expect(server.find("POST /v1/auth/magic-link")).toHaveLength(0);
});

it("requests a link and shows the check-your-email step", async () => {
  const server = mockApi({
    "GET /v1/me": signedOut(),
    "POST /v1/auth/magic-link": json({ status: "sent", message: "x" }, 202),
  });
  const { user } = renderApp("/sign-in");
  await user.type(await screen.findByLabelText("Email"), "  ada@example.com ");
  await user.click(screen.getByRole("button", { name: "Email me a link" }));
  expect(await screen.findByRole("heading", { name: "Check your email" })).toBeInTheDocument();
  expect(screen.getByText("ada@example.com")).toBeInTheDocument();
  expect(server.find("POST /v1/auth/magic-link")[0]?.body).toEqual({ email: "ada@example.com" });

  await user.click(screen.getByRole("button", { name: "Use a different email" }));
  expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
});

it("shows rate limiting in words", async () => {
  mockApi({
    "GET /v1/me": signedOut(),
    "POST /v1/auth/magic-link": apiError(429, "rate_limited", "too many requests", {
      "retry-after": "42",
    }),
  });
  const { user } = renderApp("/sign-in");
  await user.type(await screen.findByLabelText("Email"), "ada@example.com");
  await user.click(screen.getByRole("button", { name: "Email me a link" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Try again in 42s.");
  expect(screen.getByRole("alert")).toHaveTextContent("Request ID: req-123");
});

it("an already signed-in visitor goes straight to a safe `next`", async () => {
  mockApi({ "GET /v1/me": json(ME), "GET /v1/keys": json({ items: [] }) });
  const { router } = renderApp("/sign-in?next=%2Fkeys");
  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/keys");
  });
});

it("ignores an off-site `next`", async () => {
  mockApi({ "GET /v1/me": json(ME), "GET /v1/assets": json({ items: [], next_cursor: null }) });
  const { router } = renderApp("/sign-in?next=%2F%2Fevil.example");
  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/");
  });
});

it("'I've opened the link' picks up a session made in another tab", async () => {
  let signedIn = false;
  mockApi({
    "GET /v1/me": () => (signedIn ? json(ME) : signedOut()),
    "POST /v1/auth/magic-link": json({ status: "sent", message: "x" }, 202),
    "GET /v1/assets": json({ items: [], next_cursor: null }),
  });
  const { user, router } = renderApp("/sign-in");
  await user.type(await screen.findByLabelText("Email"), "ada@example.com");
  await user.click(screen.getByRole("button", { name: "Email me a link" }));
  signedIn = true;
  await user.click(await screen.findByRole("button", { name: "I've opened the link" }));
  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/");
  });
});

describe("invite-only sign-up", () => {
  const inviteOnly = () => json({ signup: "invite", contact_email: "help@example.com" }, 200);

  it("says so before and after the request, without revealing who is invited", async () => {
    mockApi({
      "GET /v1/me": signedOut(),
      "GET /v1/auth/config": inviteOnly(),
      "POST /v1/auth/magic-link": json({ status: "sent", message: "x" }, 202),
    });
    const { user } = renderApp("/sign-in");
    expect(
      await screen.findByRole("heading", { name: "Sign in or request access" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/invite-only for now/)).toBeInTheDocument();

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.click(screen.getByRole("button", { name: "Email me a link" }));
    expect(await screen.findByRole("heading", { name: "Check your email" })).toBeInTheDocument();
    expect(screen.getByText(/request for access is noted/)).toBeInTheDocument();
  });

  it("words the page for invite-only when the config cannot be read", async () => {
    mockApi({
      "GET /v1/me": signedOut(),
      "GET /v1/auth/config": apiError(503, "unavailable", "accounts are not enabled"),
    });
    renderApp("/sign-in");
    expect(
      await screen.findByRole("heading", { name: "Sign in or request access" }),
    ).toBeInTheDocument();
  });
});
