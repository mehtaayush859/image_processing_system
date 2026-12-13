import { screen, waitFor } from "@testing-library/react";

import { CSRF_HEADER } from "@/api/client";
import { renderApp } from "@/test/render";
import { apiError, json, ME, mockApi, noContent } from "@/test/server";

it.each([
  ["Sign out", "POST /v1/auth/logout"],
  ["Sign out everywhere", "POST /v1/auth/logout-all"],
])("%s ends the session and returns to sign-in", async (label, route) => {
  let signedIn = true;
  const server = mockApi({
    "GET /v1/me": () => (signedIn ? json(ME) : apiError(401, "unauthenticated", "not signed in")),
    [route]: () => {
      signedIn = false;
      return noContent();
    },
  });
  const { user, router } = renderApp("/account");
  expect(await screen.findByText(ME.email)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: label }));
  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/sign-in");
  });
  expect(server.find(route)[0]?.headers.get(CSRF_HEADER)).toBe(ME.csrf_token);
  expect(screen.getByRole("heading", { name: "Sign in" })).toBeInTheDocument();
});

it("navigation shows the signed-in user and highlights the current page", async () => {
  mockApi({ "GET /v1/me": json(ME) });
  renderApp("/account");
  const account = await screen.findByRole("link", { name: "Account" });
  expect(account).toHaveTextContent("A");
  expect(account).toHaveAttribute("aria-current", "page");
  expect(screen.getByRole("link", { name: "Library" })).not.toHaveAttribute("aria-current");
});

it("unknown pages say so inside the app", async () => {
  mockApi({ "GET /v1/me": json(ME) });
  renderApp("/nope");
  expect(await screen.findByText("Page not found")).toBeInTheDocument();
});

it("a failed session check is shown, not mistaken for signed out", async () => {
  mockApi({ "GET /v1/me": apiError(503, "unavailable", "database unavailable") });
  renderApp("/");
  expect(await screen.findByText("Can't load your account")).toBeInTheDocument();
});
