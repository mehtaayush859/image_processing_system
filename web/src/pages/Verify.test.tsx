import { screen, waitFor } from "@testing-library/react";

import { renderApp } from "@/test/render";
import { apiError, json, ME, mockApi } from "@/test/server";

import { readToken } from "./Verify";

const TOKEN = "A".repeat(20) + "b_-" + "9".repeat(20);

function openLink(hash: string) {
  globalThis.history.replaceState(null, "", `/auth/verify${hash}`);
}

it("readToken accepts only well-formed tokens", () => {
  expect(readToken(`#token=${TOKEN}`)).toBe(TOKEN);
  expect(readToken("#token=short")).toBeNull();
  expect(readToken(`#token=${TOKEN}x`)).toBeNull();
  expect(readToken("")).toBeNull();
  expect(readToken("#other=1")).toBeNull();
});

it("trades the token for a session, wipes it from the address bar and opens the library", async () => {
  openLink(`#token=${TOKEN}`);
  const server = mockApi({
    "POST /v1/auth/verify": json(ME),
    "GET /v1/assets": json({ items: [], next_cursor: null }),
  });
  const { router } = renderApp("/auth/verify");
  await waitFor(() => {
    expect(router.state.location.pathname).toBe("/");
  });
  expect(globalThis.location.hash).toBe("");
  const verify = server.find("POST /v1/auth/verify");
  expect(verify).toHaveLength(1); // once, even with StrictMode-style double effects
  expect(verify[0]?.body).toEqual({ token: TOKEN });
  expect(await screen.findByRole("heading", { name: "Your images" })).toBeInTheDocument();
  expect(server.find("GET /v1/me")).toHaveLength(0); // verify's answer seeded the session
});

it("explains an expired or used link", async () => {
  openLink(`#token=${TOKEN}`);
  mockApi({
    "POST /v1/auth/verify": apiError(401, "unauthenticated", "sign-in link is invalid or expired"),
  });
  renderApp("/auth/verify");
  expect(
    await screen.findByRole("heading", { name: "This link doesn't work" }),
  ).toBeInTheDocument();
  expect(screen.getByText("It has already been used, or it has expired.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Get a new link" })).toHaveAttribute("href", "/sign-in");
});

it("shows other failures with their request ID", async () => {
  openLink(`#token=${TOKEN}`);
  mockApi({
    "POST /v1/auth/verify": apiError(403, "permission_denied", "this account is disabled"),
  });
  renderApp("/auth/verify");
  expect(await screen.findByRole("alert")).toHaveTextContent("This account is disabled.");
  expect(screen.getByRole("alert")).toHaveTextContent("req-123");
});

it("never calls the API for a malformed link", async () => {
  openLink("#token=<script>");
  const server = mockApi({});
  renderApp("/auth/verify");
  expect(
    await screen.findByText("The sign-in link is incomplete or malformed."),
  ).toBeInTheDocument();
  expect(server.calls).toHaveLength(0);
});
