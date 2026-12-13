import { screen, waitFor, within } from "@testing-library/react";

import type { ApiKey } from "@/api/client";
import { CSRF_HEADER } from "@/api/client";
import { renderApp } from "@/test/render";
import { apiError, json, ME, mockApi, noContent } from "@/test/server";

const active: ApiKey = {
  id: "abcdefghijkl",
  name: "laptop CLI",
  scopes: ["assets:read", "search"],
  created_at: "2026-12-01T00:00:00Z",
  expires_at: null,
  revoked_at: null,
};
const revoked: ApiKey = {
  ...active,
  id: "mnopqrstuvwx",
  name: "old",
  revoked_at: "2026-12-02T00:00:00Z",
};
const expired: ApiKey = {
  ...active,
  id: "yzabcdefghij",
  name: "temp",
  expires_at: "2026-01-01T00:00:00Z",
};

it("lists keys with their state; only active ones can be revoked", async () => {
  mockApi({ "GET /v1/me": json(ME), "GET /v1/keys": json({ items: [active, revoked, expired] }) });
  renderApp("/keys");
  const rows = await screen.findAllByRole("listitem");
  expect(within(rows[0] as HTMLElement).getByText("Active")).toBeInTheDocument();
  expect(within(rows[1] as HTMLElement).getByText("Revoked")).toBeInTheDocument();
  expect(within(rows[2] as HTMLElement).getByText("Expired")).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Revoke" })).toHaveLength(1);
  expect(screen.getByText("sg_abcdefghijkl_…")).toBeInTheDocument();
});

it("creates a key and shows the secret exactly once", async () => {
  const secret = `sg_${active.id}_${"s".repeat(43)}`;
  const server = mockApi({
    "GET /v1/me": json(ME),
    "GET /v1/keys": json({ items: [] }),
    "POST /v1/keys": json({ key: secret, info: active }, 201),
  });
  const { user } = renderApp("/keys");
  await user.type(await screen.findByLabelText("Name"), "laptop CLI");
  await user.click(screen.getByRole("checkbox", { name: "Ask" }));
  await user.click(screen.getByRole("button", { name: "1 year" }));
  await user.click(screen.getByRole("button", { name: "Create key" }));

  expect(await screen.findByRole("heading", { name: "Copy your new key" })).toBeInTheDocument();
  expect(screen.getByText(secret)).toBeInTheDocument();
  const [call] = server.find("POST /v1/keys");
  expect(call?.body).toEqual({
    name: "laptop CLI",
    scopes: ["assets:read", "search", "ask"],
    expires_in_days: 365,
  });
  expect(call?.headers.get(CSRF_HEADER)).toBe(ME.csrf_token);

  await user.click(screen.getByRole("button", { name: "Copy" }));
  expect(await screen.findByRole("button", { name: "Copied" })).toBeInTheDocument();
  expect(await navigator.clipboard.readText()).toBe(secret); // user-event's clipboard stub
  await user.click(screen.getByRole("button", { name: "Done" }));
  expect(screen.queryByText(secret)).not.toBeInTheDocument();
});

it("validates the name and permissions locally", async () => {
  const server = mockApi({ "GET /v1/me": json(ME), "GET /v1/keys": json({ items: [] }) });
  const { user } = renderApp("/keys");
  await user.type(await screen.findByLabelText("Name"), "<script>");
  await user.click(screen.getByRole("button", { name: "Create key" }));
  expect(screen.getByText("1–40 letters, digits, space, _ . -")).toBeInTheDocument();
  await user.click(screen.getByRole("checkbox", { name: "Read images" }));
  await user.click(screen.getByRole("checkbox", { name: "Search" }));
  expect(screen.getByText("Choose at least one permission.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Create key" })).toBeDisabled();
  expect(server.find("POST /v1/keys")).toHaveLength(0);
});

it("shows the key cap from the server", async () => {
  mockApi({
    "GET /v1/me": json(ME),
    "GET /v1/keys": json({ items: [] }),
    "POST /v1/keys": apiError(409, "quota_exceeded", "you have the maximum number of active keys"),
  });
  const { user } = renderApp("/keys");
  await user.type(await screen.findByLabelText("Name"), "one more");
  await user.click(screen.getByRole("button", { name: "Create key" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("maximum number of active keys");
});

it("revokes after confirmation", async () => {
  let items = [active];
  const server = mockApi({
    "GET /v1/me": json(ME),
    "GET /v1/keys": () => json({ items }),
    [`DELETE /v1/keys/${active.id}`]: () => {
      items = [{ ...active, revoked_at: "2026-12-12T00:00:00Z" }];
      return noContent();
    },
  });
  const { user } = renderApp("/keys");
  await user.click(await screen.findByRole("button", { name: "Revoke" }));
  expect(screen.getByRole("heading", { name: "Revoke this key?" })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Revoke key" }));
  await waitFor(() => {
    expect(screen.getByText("Revoked")).toBeInTheDocument();
  });
  expect(server.find(`DELETE /v1/keys/${active.id}`)[0]?.headers.get(CSRF_HEADER)).toBe(
    ME.csrf_token,
  );
});
