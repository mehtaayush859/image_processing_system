import { screen } from "@testing-library/react";

import { renderApp } from "@/test/render";
import { apiError, json, mockApi } from "@/test/server";

const signedOut = () => apiError(401, "unauthenticated", "not signed in");

it("the privacy page is public and names the contact address", async () => {
  mockApi({
    "GET /v1/me": signedOut(),
    "GET /v1/auth/config": json({ signup: "invite", contact_email: "help@example.com" }),
  });
  renderApp("/privacy");
  expect(await screen.findByRole("heading", { name: "Privacy", level: 1 })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "How long" })).toBeInTheDocument();
  expect(await screen.findByRole("link", { name: "help@example.com" })).toHaveAttribute(
    "href",
    "mailto:help@example.com",
  );
});

it("the terms page is public and works without a contact address", async () => {
  mockApi({ "GET /v1/me": signedOut() });
  renderApp("/terms");
  expect(await screen.findByRole("heading", { name: "Terms", level: 1 })).toBeInTheDocument();
  expect(screen.getByText(/contact details the operator/)).toBeInTheDocument();
});

it("sign-in links to both policies", async () => {
  mockApi({ "GET /v1/me": signedOut() });
  renderApp("/sign-in");
  expect(await screen.findByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
  expect(screen.getByRole("link", { name: "Terms" })).toHaveAttribute("href", "/terms");
});
